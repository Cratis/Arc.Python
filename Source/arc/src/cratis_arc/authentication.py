# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Authentication: a chain of handlers decides who the caller is.

Handlers run in order; the first that recognizes the request decides. *Authenticated* supplies the principal and
stops the chain; *failed* is terminal and surfaces as a generic 401; *anonymous* lets later handlers try.

Handlers do not combine: one decides who the caller is. What the application adds to that caller (the roles it keeps
in its own store, claims derived from others) is a :class:`ClaimsTransformation` or a :class:`RolesProvider`, which
run after a handler authenticated the request.

:class:`ForwardedIdentityHandler` reads the ``x-ms-client-principal`` headers that Azure Container Apps, Azure App
Service and Cratis Lens send. Unsigned forwarded headers authenticate nothing unless the application opts in
(``ArcOptions.trust_forwarded_identity_headers``), and only behind ingress that strips them from clients. An
on-behalf session (``x-cratis-on-behalf-*``) is authenticated only when its assertion verifies
(:mod:`cratis_arc.on_behalf`).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal, Protocol

from .context import ANONYMOUS, Claim, Principal

if TYPE_CHECKING:
    from .forwarded_identity_hop import ForwardedIdentityClientCertificateOptions
    from .on_behalf import OnBehalfOfOptions, OnBehalfOfReplayCache

__all__ = [
    "AuthenticationHandler",
    "AuthenticationRefused",
    "ClaimsTransformation",
    "RolesProvider",
    "AuthenticationRequest",
    "AuthenticationResult",
    "ForwardedIdentityHandler",
    "authenticate",
    "principal_from_client_principal",
]

ROLE_CLAIM_TYPES = (
    "roles",
    "role",
    "http://schemas.microsoft.com/ws/2008/06/identity/claims/role",
)


@dataclass(frozen=True)
class AuthenticationRequest:
    """What a handler reads.

    ``headers`` has lowercase names and one value each; ``raw_headers`` has every header as sent, in order, and
    ``raw_target`` the path as received, still escaped, for handlers that verify a signature over them.
    ``client_certificate_chain`` is the client certificate chain (PEM, the client's first) the ASGI server reports
    through the ASGI TLS extension: ``None`` without TLS details, empty when the peer presented no certificate.
    """

    headers: Mapping[str, str]
    cookies: Mapping[str, str]
    query: Mapping[str, str]
    path: str
    method: str
    raw_headers: Sequence[tuple[str, str]] = ()
    raw_target: str | None = None
    client_certificate_chain: Sequence[str] | None = None


@dataclass(frozen=True)
class AuthenticationResult:
    """What a handler decided. ``rehearsal_proof`` is what a verified forwarded identity proof says about the
    rehearsal of the request (:class:`~cratis_arc.forwarded_identity.ForwardedRehearsalProof`), if anything."""

    outcome: Literal["authenticated", "failed", "anonymous"]
    principal: Principal = ANONYMOUS
    reason: str = ""
    rehearsal_proof: Any = None

    @classmethod
    def authenticated(cls, principal: Principal) -> AuthenticationResult:
        return cls("authenticated", principal)

    @classmethod
    def failed(cls, reason: str = "") -> AuthenticationResult:
        return cls("failed", ANONYMOUS, reason)

    @classmethod
    def anonymous(cls) -> AuthenticationResult:
        return cls("anonymous")


class AuthenticationHandler(Protocol):
    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult: ...


def principal_from_client_principal(payload: Mapping[str, Any], *, user_id: str = "", name: str = "") -> Principal:
    """A principal from a decoded ``x-ms-client-principal`` document."""
    claims: list[Claim] = []
    for claim in payload.get("claims") or []:
        if isinstance(claim, Mapping):
            claim_type = str(claim.get("typ", claim.get("type", "")))
            value = claim.get("val", claim.get("value", ""))
            if claim_type:
                claims.append(Claim(claim_type, str(value)))
    roles = [str(r) for r in payload.get("userRoles") or [] if isinstance(r, str)]
    roles += [c.value for c in claims if c.type in ROLE_CLAIM_TYPES]
    roles = [r for r in dict.fromkeys(roles) if r not in ("anonymous",)]
    identifier = user_id or str(payload.get("userId") or "")
    if not identifier:
        for claim_type in ("sub", "oid", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier"):
            identifier = next((c.value for c in claims if c.type == claim_type), "")
            if identifier:
                break
    display = name or str(payload.get("userDetails") or "")
    if not display:
        display = next((c.value for c in claims if c.type in ("name", "preferred_username")), "")
    return Principal(
        id=identifier,
        name=display,
        roles=tuple(roles),
        claims=tuple(claims),
        is_authenticated=bool(identifier),
        identity_provider=str(payload.get("identityProvider") or payload.get("auth_typ") or ""),
        raw=dict(payload),
    )


class ForwardedIdentityHandler:
    """Authenticates from ``x-ms-client-principal``, ``-id`` and ``-name`` headers.

    Requests without the headers are anonymous; a header that cannot be decoded fails authentication. A request with
    an on-behalf header (``x-cratis-on-behalf-actor`` or ``-assertion``) is authenticated as the represented user,
    with the actor as :attr:`~cratis_arc.Principal.actor`, only when ``on_behalf_of`` is given and its assertion
    verifies; otherwise authentication fails.

    Args:
        on_behalf_of: How to verify on-behalf sessions; ``None`` refuses them.
        tenant_header: The tenant header the host resolves tenants from, which an assertion binds.
        now: The current time in Unix seconds; the system clock by default.
        replays: Where accepted assertions are remembered; the cache the process shares by default.
        client_certificate: Read the headers only from a connection whose immediate peer presents AuthProxy's client
            certificate, when required; otherwise the request is anonymous to this handler.
    """

    def __init__(
        self,
        on_behalf_of: OnBehalfOfOptions | None = None,
        *,
        tenant_header: str | None = None,
        now: Callable[[], float] | None = None,
        replays: OnBehalfOfReplayCache | None = None,
        client_certificate: ForwardedIdentityClientCertificateOptions | None = None,
    ) -> None:
        self.on_behalf_of = on_behalf_of
        self.tenant_header = tenant_header.strip().lower() if tenant_header and tenant_header.strip() else None
        self._now = now or time.time
        self._replays = replays
        self.client_certificate = client_certificate

    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult:
        from .forwarded_identity_hop import AUTHENTICATED, NOT_REQUIRED, admit_request
        from .on_behalf import ACTOR_HEADER, ASSERTION_HEADER, OnBehalfOfFailures, is_on_behalf_forward

        if admit_request(request, self.client_certificate) not in (NOT_REQUIRED, AUTHENTICATED):
            return AuthenticationResult.anonymous()
        encoded = request.headers.get("x-ms-client-principal")
        user_id = request.headers.get("x-ms-client-principal-id", "")
        name = request.headers.get("x-ms-client-principal-name", "")
        on_behalf = is_on_behalf_forward(request.headers)
        if on_behalf and (not encoded or not user_id):
            return AuthenticationResult.failed(OnBehalfOfFailures.MISSING_REPRESENTED_USER)
        if not encoded and not user_id:
            return AuthenticationResult.anonymous()
        payload: dict[str, Any] = {}
        if encoded:
            try:
                padded = encoded + "=" * (-len(encoded) % 4)
                decoded = json.loads(base64.b64decode(padded, validate=False).decode("utf-8"))
            except (ValueError, binascii.Error, UnicodeDecodeError):
                return AuthenticationResult.failed("The forwarded client principal could not be read")
            if not isinstance(decoded, dict):
                return AuthenticationResult.failed("The forwarded client principal could not be read")
            payload = decoded
        principal = principal_from_client_principal(payload, user_id=user_id, name=name)
        if on_behalf:
            return self._on_behalf(request, principal, payload, ACTOR_HEADER, ASSERTION_HEADER)
        if not principal.is_authenticated:
            return AuthenticationResult.anonymous()
        return AuthenticationResult.authenticated(principal)

    def _on_behalf(
        self, request: AuthenticationRequest, principal: Principal, payload: Mapping[str, Any], *names: str
    ) -> AuthenticationResult:
        from .on_behalf import OnBehalfOfForward, attach_actor

        raw = list(request.raw_headers) or list(request.headers.items())

        def single(name: str) -> str | None:
            values = [v for k, v in raw if k.lower() == name]
            return ",".join(values) if values else None

        actor_header, assertion_header = names
        target = request.raw_target.split("?", 1)[0] if request.raw_target is not None else request.path
        forward = OnBehalfOfForward(
            principal=request.headers.get("x-ms-client-principal", ""),
            principal_id=request.headers.get("x-ms-client-principal-id", ""),
            actor=single(actor_header),
            assertion=single(assertion_header),
            tenant=request.headers.get(self.tenant_header) if self.tenant_header else None,
            method=request.method,
            path=target,
        )
        represented = str(payload.get("userId") or "")
        verified, failure, _ = attach_actor(
            forward, principal, represented, self.on_behalf_of, self._now(), replays=self._replays
        )
        if verified is None:
            return AuthenticationResult.failed(failure or "")
        return AuthenticationResult.authenticated(verified)


class AuthenticationRefused(Exception):
    """Raised by a :class:`ClaimsTransformation` or :class:`RolesProvider` that cannot complete the principal.

    The request is refused as not authenticated (401) and ``reason`` is logged, never sent to the caller, so a caller
    never continues with fewer roles than they have. Any other exception is a server failure (500).
    """

    def __init__(self, reason: str = "") -> None:
        super().__init__(reason)
        self.reason = reason


class ClaimsTransformation(Protocol):
    """Enriches the authenticated principal before anything uses it.

    A handler says who the caller is; a claims transformation is what the application adds on top of that, whichever
    handler authenticated the caller: the roles it keeps in its own store, a tenant, a claim derived from another. It
    is the counterpart of ASP.NET Core's ``IClaimsTransformation`` and of the claims transformation of Arc for .NET,
    TypeScript, Go, Kotlin and Elixir.

    Transformations run once per request after a handler authenticated the caller, in order, each receiving what the
    one before returned. They never run for an anonymous caller or after a failed authentication. A principal that is
    not authenticated is refused like :class:`AuthenticationRefused`. Nothing a transformation returns is cached; the
    source it reads decides how fresh its answer is.
    """

    async def transform(self, principal: Principal, request: AuthenticationRequest) -> Principal: ...


class RolesProvider(Protocol):
    """Supplies the roles of an authenticated principal from the application's own source.

    The credential says who the caller is and may carry roles of its own. The roles an application actually grants
    are its own business: a membership, an access projection, a directory. A roles provider returns them, and Arc
    **adds** them to the roles the principal already has, without duplicates. Nothing the credential said is removed.

    A roles provider is a claims transformation that only adds roles, so it runs at the same moments. Providers run in
    order, after the transformations, each seeing the roles the ones before added. Raise
    :class:`AuthenticationRefused` when the roles cannot be determined.
    """

    async def roles(self, principal: Principal, request: AuthenticationRequest) -> Sequence[str]: ...


_logger = logging.getLogger("cratis_arc.authentication")


async def authenticate(
    handlers: list[AuthenticationHandler],
    request: AuthenticationRequest,
    *,
    transformations: Sequence[ClaimsTransformation] = (),
    roles_providers: Sequence[RolesProvider] = (),
    report: Callable[[str], None] | None = None,
) -> AuthenticationResult:
    """Run the handler chain, then the claims transformations and the roles providers on the principal it built.

    ``report`` is told why a step refused the request; by default the reason is logged.
    """
    for handler in handlers:
        result = await handler.authenticate(request)
        if result.outcome == "failed":
            return result
        if result.outcome == "authenticated":
            if not transformations and not roles_providers:
                return result
            return await _enrich(result, request, transformations, roles_providers, report or _logger.warning)
    return AuthenticationResult.anonymous()


async def _enrich(
    result: AuthenticationResult,
    request: AuthenticationRequest,
    transformations: Sequence[ClaimsTransformation],
    roles_providers: Sequence[RolesProvider],
    report: Callable[[str], None],
) -> AuthenticationResult:
    principal = result.principal
    try:
        for transformation in transformations:
            principal = await transformation.transform(principal, request)
            if not isinstance(principal, Principal) or not principal.is_authenticated:
                raise AuthenticationRefused("claims transformation returned a principal that is not authenticated")
        for provider in roles_providers:
            granted = await provider.roles(principal, request)
            if isinstance(granted, str) or any(not isinstance(role, str) for role in granted):
                raise AuthenticationRefused("roles provider returned roles that are not strings")
            principal = replace(principal, roles=tuple(dict.fromkeys((*principal.roles, *granted))))
    except AuthenticationRefused as refused:
        report(refused.reason or "a claims transformation or roles provider could not complete the principal")
        return AuthenticationResult.failed(refused.reason)
    return replace(result, principal=principal)
