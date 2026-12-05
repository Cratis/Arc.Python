# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Where to connect, and as whom, per tenant: the connection resolution contract shared by every Arc.

There are two slots, ``connection`` (the connection string and database) and ``identity`` (user name and password,
or an access token). Each takes a resolver: an async callable ``(ConnectionRequest) -> ResolvedConnection | None``,
a :class:`TemplateResolver` for placement that follows a naming rule, or an :class:`HttpResolver` that calls your
platform over the `connection resolution contract
<https://github.com/Cratis/Arc/blob/main/Documentation/connection-resolution-contract.md>`_. The ``connection``
answer is applied first and the ``identity`` answer on top of it; parts left out stay as configured, and an
identity replaces the one before it as a whole.

Answers are cached in memory by purpose and tenant, never by credential: until one minute before their
``expires_at``, else for ``cache_duration`` seconds. A connection that fails to authenticate drops its cached
answer. Clients are shared per server and identity, never across identities.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import inspect
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from cratis_arc.context import is_default_tenant

if TYPE_CHECKING:
    from pymongo import AsyncMongoClient

    from .extension import MongoDB

__all__ = [
    "Connection",
    "ConnectionRequest",
    "ConnectionResolution",
    "ConnectionResolutionError",
    "ConnectionResolver",
    "HttpResolver",
    "Identity",
    "Purpose",
    "ResolvedConnection",
    "TemplateResolver",
]

logger = logging.getLogger("cratis_arc_mongodb")

Purpose = Literal["runtime", "schema"]

_REFRESH_MARGIN = 60.0


class ConnectionResolutionError(RuntimeError):
    """A resolver could not say where to connect; the connection that needed it fails."""


@dataclass(frozen=True)
class ConnectionRequest:
    """What is being connected: ``storage`` (``MongoDB``), ``purpose`` and ``scope`` (``{"tenant": "acme"}``).

    The tenant is ``Default`` when none is set.
    """

    storage: str
    purpose: Purpose
    scope: Mapping[str, str]

    def to_wire(self) -> dict[str, Any]:
        """The request body of the contract."""
        return {"storage": self.storage, "purpose": self.purpose.capitalize(), "scope": dict(self.scope)}


@dataclass(frozen=True)
class Identity:
    """Who to connect as: a user name and password (SCRAM), or an access token (MONGODB-OIDC)."""

    user_name: str | None = None
    password: str | None = field(default=None, repr=False)
    access_token: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ResolvedConnection:
    """What a resolver answers. Every part is optional; ``None`` keeps what was configured.

    A resolved ``database`` replaces the ``<database>+<tenant>`` naming entirely, including for the default tenant.
    """

    connection_string: str | None = None
    database: str | None = None
    schema: str | None = None
    identity: Identity | None = None
    expires_at: dt.datetime | None = None


ConnectionResolver = Callable[[ConnectionRequest], Awaitable[ResolvedConnection | None] | ResolvedConnection | None]
"""Answers a request; ``None`` changes nothing. Raise :class:`ConnectionResolutionError` to fail."""


@dataclass(frozen=True)
class ConnectionResolution:
    """The resolvers of the two slots and how long an answer without ``expires_at`` is kept (seconds)."""

    connection: ConnectionResolver | None = None
    identity: ConnectionResolver | None = None
    cache_duration: float = 300.0


_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_]+)\}")


@dataclass(frozen=True)
class TemplateResolver:
    """Place tenants with a naming rule: ``TemplateResolver(database="tenant-{tenant}")``.

    A template may use any scope value in braces (``{tenant}``), ``{purpose}`` and ``{storage}``. A placeholder
    without a value fails instead of connecting somewhere unintended.
    """

    connection_string: str | None = None
    database: str | None = None

    def __call__(self, request: ConnectionRequest) -> ResolvedConnection:
        values = {**request.scope, "purpose": request.purpose.capitalize(), "storage": request.storage}
        return ResolvedConnection(
            connection_string=_render(self.connection_string, values), database=_render(self.database, values)
        )


def _render(template: str | None, values: Mapping[str, str]) -> str | None:
    if template is None:
        return None

    def substitute(match: re.Match[str]) -> str:
        value = values.get(match.group(1))
        if not value:
            raise ConnectionResolutionError(f"The template placeholder {match.group(0)} has no value.")
        return value

    return _PLACEHOLDER.sub(substitute, template)


@dataclass(frozen=True)
class HttpResolver:
    """Ask your platform where to connect: ``POST`` the request to ``endpoint`` and read the answer.

    ``200`` with a JSON object applies the parts present, ``204`` keeps the configured connection, any other status
    fails the connection. ``headers`` are sent with every call (an API key, for instance); ``token`` is an optional
    async callable returning a bearer token for ``Authorization``. Serve the endpoint over HTTPS: answers carry
    credentials. Credentials are never logged.
    """

    endpoint: str
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    timeout: float = 10.0
    token: Callable[[], Awaitable[str]] | None = field(default=None, repr=False)

    async def __call__(self, request: ConnectionRequest) -> ResolvedConnection | None:
        headers = {"Content-Type": "application/json; charset=utf-8", **self.headers}
        if self.token is not None:
            headers["Authorization"] = f"Bearer {await self.token()}"
        body = json.dumps(request.to_wire()).encode("utf-8")
        status, payload = await asyncio.to_thread(self._post, body, headers)
        if status == 204:
            return None
        if status != 200:
            raise ConnectionResolutionError(f"The resolver endpoint answered {status}.")
        return parse_resolution(payload)

    def _post(self, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        call = urllib.request.Request(self.endpoint, data=body, headers=headers, method="POST")  # noqa: S310
        try:
            with urllib.request.urlopen(call, timeout=self.timeout) as response:  # noqa: S310
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b""
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ConnectionResolutionError(f"The resolver endpoint could not be called: {error}") from None


def parse_resolution(payload: bytes | str) -> ResolvedConnection:
    """Read a ``200`` answer of the contract; property names are matched without regard to case."""
    try:
        body = json.loads(payload)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ConnectionResolutionError("The resolver endpoint did not answer a JSON object.")
    values = {str(k).lower(): v for k, v in body.items()}
    identity: Identity | None = None
    if isinstance(values.get("identity"), dict):
        parts = {str(k).lower(): v for k, v in values["identity"].items()}
        identity = Identity(parts.get("username"), parts.get("password"), parts.get("accesstoken"))
    expires_at: dt.datetime | None = None
    if isinstance(values.get("expiresat"), str):
        try:
            expires_at = dt.datetime.fromisoformat(values["expiresat"].replace("Z", "+00:00"))
        except ValueError:
            expires_at = None
    return ResolvedConnection(
        connection_string=values.get("connectionstring"),
        database=values.get("database"),
        schema=values.get("schema"),
        identity=identity,
        expires_at=expires_at,
    )


def scope_tenant(tenant: str | None) -> str:
    """The tenant as the contract names it: ``Default`` for the default tenant."""
    return "Default" if is_default_tenant(tenant) else str(tenant)


def apply_answer(base: ResolvedConnection, answer: ResolvedConnection) -> ResolvedConnection:
    """Apply an answer on top of what was resolved before it. The identity is replaced as a whole."""
    expires = [e for e in (base.expires_at, answer.expires_at) if e is not None]
    return ResolvedConnection(
        connection_string=answer.connection_string or base.connection_string,
        database=answer.database or base.database,
        schema=answer.schema or base.schema,
        identity=answer.identity or base.identity,
        expires_at=min(expires) if expires else None,
    )


@dataclass(frozen=True)
class Connection:
    """A resolved connection: the client to use and the database of the tenant."""

    client: AsyncMongoClient[Any]
    database: str
    key: str


class _TokenHolder:
    """The access token of one client. The driver asks it for a token; when the token is missing, expired or was
    rejected, it resolves again, so a rotated token is picked up."""

    def __init__(self, connections: Connections, purpose: Purpose, tenant: str | None, resolved: ResolvedConnection):
        self._connections = connections
        self._purpose = purpose
        self._tenant = tenant
        self._resolved = resolved

    def update(self, resolved: ResolvedConnection) -> None:
        self._resolved = resolved

    def token(self, refresh: bool) -> tuple[str, float | None]:
        resolved = self._resolved
        if refresh or _expired(resolved.expires_at):
            self._connections.invalidate(self._tenant, self._purpose)
            resolved = _run_blocking(self._connections.resolve(self._tenant, self._purpose))
            self._resolved = resolved
        token = resolved.identity.access_token if resolved.identity else None
        if not token:
            raise ConnectionResolutionError("The identity resolver gave no access token.")
        expires_in = None
        if resolved.expires_at is not None:
            expires_in = max(0.0, (resolved.expires_at - dt.datetime.now(dt.UTC)).total_seconds())
        return token, expires_in


def _expired(expires_at: dt.datetime | None) -> bool:
    return expires_at is not None and expires_at.timestamp() - _REFRESH_MARGIN <= time.time()


def _run_blocking(awaitable: Awaitable[Any]) -> Any:
    # The driver asks for OIDC tokens synchronously, on the event loop: resolve on a thread of its own.
    result: dict[str, Any] = {}

    def run() -> None:
        try:
            result["value"] = asyncio.run(_as_coroutine(awaitable))
        except BaseException as error:  # noqa: BLE001
            result["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join()
    if "error" in result:
        raise result["error"]
    return result["value"]


async def _as_coroutine(awaitable: Awaitable[Any]) -> Any:
    return await awaitable


class Connections:
    """Resolves the connection of a tenant and shares clients per server and identity."""

    def __init__(self, mongodb: MongoDB) -> None:
        self._mongodb = mongodb
        self._resolutions: dict[tuple[str, Purpose], tuple[float, ResolvedConnection]] = {}
        self._clients: dict[str, AsyncMongoClient[Any]] = {}
        self._token_holders: dict[str, _TokenHolder] = {}
        self._lock = asyncio.Lock()

    async def connect(self, tenant: str | None, purpose: Purpose = "runtime") -> Connection:
        """The client and database for ``tenant``."""
        resolved = await self.resolve(tenant, purpose)
        key = self._client_key(resolved, tenant, purpose)
        client = self._clients.get(key)
        if client is None:
            client = self._clients[key] = self._create_client(resolved, tenant, purpose)
        elif key in self._token_holders:
            self._token_holders[key].update(resolved)
        database = resolved.database or self._mongodb.database_resolver(
            None if is_default_tenant(tenant) else tenant, self._mongodb
        )
        return Connection(client=client, database=database, key=key)

    def base_client(self) -> AsyncMongoClient[Any]:
        """The client of the configured server, without tenant resolution."""
        resolved = ResolvedConnection(connection_string=self._mongodb.server_resolver(self._mongodb))
        key = self._client_key(resolved, None, "runtime")
        client = self._clients.get(key)
        if client is None:
            client = self._clients[key] = self._create_client(resolved, None, "runtime")
        return client

    def invalidate(self, tenant: str | None, purpose: Purpose = "runtime") -> None:
        """Drop the cached answer of a tenant, so the next connection resolves again."""
        self._resolutions.pop((scope_tenant(tenant), purpose), None)

    async def resolve(self, tenant: str | None, purpose: Purpose = "runtime") -> ResolvedConnection:
        """The resolved connection of a tenant, from the cache while it is valid."""
        key = (scope_tenant(tenant), purpose)
        cached = self._resolutions.get(key)
        now = time.time()
        if cached is not None and cached[0] > now:
            return cached[1]
        async with self._lock:
            cached = self._resolutions.get(key)
            if cached is not None and cached[0] > now:
                return cached[1]
            resolved = await self._resolve(tenant, purpose)
            resolution = self._mongodb.connection_resolution
            if resolved.expires_at is not None:
                expires = resolved.expires_at.timestamp() - _REFRESH_MARGIN
            else:
                expires = now + (resolution.cache_duration if resolution else 300.0)
            self._resolutions[key] = (expires, resolved)
            return resolved

    async def _resolve(self, tenant: str | None, purpose: Purpose) -> ResolvedConnection:
        resolved = ResolvedConnection(connection_string=self._mongodb.server_resolver(self._mongodb))
        resolution = self._mongodb.connection_resolution
        if resolution is None:
            return resolved
        request = ConnectionRequest("MongoDB", purpose, {"tenant": scope_tenant(tenant)})
        for resolver in (resolution.connection, resolution.identity):
            if resolver is None:
                continue
            answer = resolver(request)
            if inspect.isawaitable(answer):
                answer = await answer
            if answer is not None:
                resolved = apply_answer(resolved, answer)
        return resolved

    def _client_key(self, resolved: ResolvedConnection, tenant: str | None, purpose: Purpose) -> str:
        identity = resolved.identity or Identity()
        if identity.access_token:
            # One client per server and tenant; the token holder hands it fresh tokens.
            who = f"oidc:{purpose}:{scope_tenant(tenant)}"
        else:
            secret = hashlib.sha256((identity.password or "").encode()).hexdigest()
            who = f"{identity.user_name or ''}:{secret}"
        return f"{resolved.connection_string}|{who}"

    def _create_client(
        self, resolved: ResolvedConnection, tenant: str | None, purpose: Purpose
    ) -> AsyncMongoClient[Any]:
        from pymongo import AsyncMongoClient

        if not resolved.connection_string:
            raise ConnectionResolutionError("No MongoDB connection string was configured or resolved.")
        options: dict[str, Any] = {"uuidRepresentation": "standard", "tz_aware": True, "tzinfo": dt.UTC}
        if self._mongodb.direct_connection is not None:
            options["directConnection"] = self._mongodb.direct_connection
        if self._mongodb.max_pool_size is not None:
            options["maxPoolSize"] = self._mongodb.max_pool_size
        identity = resolved.identity
        if identity is not None and identity.access_token:
            holder = _TokenHolder(self, purpose, tenant, resolved)
            options["authMechanism"] = "MONGODB-OIDC"
            options["authMechanismProperties"] = {"OIDC_CALLBACK": _oidc_callback(holder)}
            self._token_holders[self._client_key(resolved, tenant, purpose)] = holder
        elif identity is not None and identity.user_name:
            options["username"] = identity.user_name
            options["password"] = identity.password or ""
        options.update(self._mongodb.client_options)
        return AsyncMongoClient(resolved.connection_string, **options)

    async def close(self) -> None:
        """Close every client."""
        clients = list(self._clients.values())
        self._clients.clear()
        self._token_holders.clear()
        for client in clients:
            await client.close()


def _oidc_callback(holder: _TokenHolder) -> Any:
    from pymongo.auth_oidc import OIDCCallback, OIDCCallbackContext, OIDCCallbackResult

    class _Callback(OIDCCallback):
        def __init__(self) -> None:
            self._calls = 0

        def fetch(self, context: OIDCCallbackContext) -> OIDCCallbackResult:
            # The first call uses the resolved token; the driver calls again when it was rejected.
            refresh = self._calls > 0
            self._calls += 1
            token, expires_in = holder.token(refresh)
            return OIDCCallbackResult(access_token=token, expires_in_seconds=expires_in)

    return _Callback()
