# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The ASGI host: the Arc HTTP contract on Starlette.

Run it with any ASGI server (``uvicorn library.main:app``), or mount it into a FastAPI or Starlette application
(``app.mount("/", arc.asgi())``).
"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from starlette.applications import Starlette
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocket

from ..authorization_manifest import authorization_manifest, roles_of
from ..caller_identity import lacks_caller_identity
from ..context import ArcContext, QueryContext
from ..descriptors import CommandDescriptor, QueryDescriptor
from ..identity import resolve_identity
from ..introspection import commands_catalog, identity_details_schema, queries_catalog
from ..rehearsals.endpoints import LIST_ROUTE, SELECTABLE_ROUTE, list_rehearsals, selectable_route
from ..rehearsals.resolution import REHEARSAL_MISMATCH
from ..rehearsals.switching import switching_status
from ..results import CommandResult, QueryResult, ValidationResult
from ..structure import application_structure
from ..wire import dumps, encode
from .request import (
    AuthenticationFailed,
    RehearsalMismatch,
    RehearsalRefused,
    build_context,
    correlation_of,
    query_context_from,
    split_query_string,
)

if TYPE_CHECKING:
    from ..application import Arc

__all__ = ["ArcHost", "create_app"]

logger = logging.getLogger("cratis_arc")

MAX_BODY_BYTES = 4 * 1024 * 1024


def _set_query_cache_headers(response: Response) -> None:
    headers = response.headers
    headers["Cache-Control"] = (
        "no-cache, no-store, private" if response.media_type == "text/event-stream" else "private, no-store"
    )
    vary = [value for value in headers.getlist("Vary") if value.strip()]
    fields = {field.strip().lower() for value in vary for field in value.split(",")}
    if not fields.intersection({"cookie", "*"}):
        headers["Vary"] = ", ".join([*vary, "Cookie"])


class ArcResponse(Response):
    media_type = "application/json"

    def __init__(self, content: Any, status_code: int = 200, headers: dict[str, str] | None = None) -> None:
        super().__init__(dumps(content), status_code=status_code, headers=headers)

    def render(self, content: Any) -> bytes:
        return content if isinstance(content, bytes) else dumps(content)


class ArcHost:
    """The raw ASGI dispatcher behind :func:`create_app`."""

    def __init__(self, arc: Arc) -> None:
        self.arc = arc.build()
        # Mounted hosts do not receive lifespan startup, so validate during host setup.
        roles_of(self.arc)
        self.commands: dict[str, CommandDescriptor] = {d.route.rstrip("/").lower(): d for d in self.arc.commands}
        self.validations: dict[str, CommandDescriptor] = {
            (d.route.rstrip("/") + "/validate").lower(): d for d in self.arc.commands
        }
        self.queries: dict[str, QueryDescriptor] = {q.route.rstrip("/").lower(): q for q in self.arc.queries}
        from .observable_host import ObservableHost

        self.observables = ObservableHost(self.arc, self)

    # -- helpers ------------------------------------------------------------------------------------------------

    def correlation_headers(self, context: ArcContext | None, connection: HTTPConnection) -> dict[str, str]:
        correlation = (
            context.correlation_id
            if context
            else correlation_of(self.arc, {k.lower(): v for k, v in connection.headers.items()})
        )
        return {self.arc.options.correlation_header: str(correlation)}

    def json(
        self, context: ArcContext | None, connection: HTTPConnection, status: int, body: Any, **headers: str
    ) -> Response:
        merged = self.correlation_headers(context, connection)
        merged.update(headers)
        return ArcResponse(body, status_code=status, headers=merged)

    async def context_or_401(self, connection: HTTPConnection) -> ArcContext | Response:
        """The context of a request, or the response refusing it: ``401`` when authentication failed, ``403`` when it
        asks for a rehearsal it may not use, ``409`` when it runs in another rehearsal than it expects."""
        context = await build_context(self.arc, connection)
        if isinstance(context, RehearsalMismatch):
            return ArcResponse(
                {"refusal": REHEARSAL_MISMATCH, "effective": context.effective},
                status_code=409,
                headers={self.arc.options.correlation_header: str(context.correlation_id)},
            )
        if isinstance(context, RehearsalRefused):
            return ArcResponse(
                {"refusal": context.refusal},
                status_code=403,
                headers={self.arc.options.correlation_header: str(context.correlation_id)},
            )
        if isinstance(context, AuthenticationFailed):
            return ArcResponse(
                {"message": "Authentication failed."},
                status_code=401,
                headers={self.arc.options.correlation_header: str(context.correlation_id)},
            )
        return context

    def discovery_allowed(self, context: ArcContext) -> Response | None:
        mode = self.arc.options.introspection_mode
        if mode == "authenticated" and not context.principal.is_authenticated:
            return ArcResponse({"message": "Authentication is required."}, status_code=401)
        return None

    # -- ASGI ---------------------------------------------------------------------------------------------------

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await self._websocket(scope, receive, send)
            return
        if scope["type"] != "http":  # pragma: no cover
            return
        request = Request(scope, receive)
        try:
            response = await self.dispatch(request)
        except Exception:  # noqa: BLE001
            logger.exception("Unhandled error in the Arc host")
            response = ArcResponse({"message": "An error occurred while processing the request."}, status_code=500)
        if response is None:
            response = Response("Not found.", status_code=404, media_type="text/plain")
        # Apply the same policy to early refusals and to responses built by the host on errors.
        if getattr(request.state, "_arc_query_request", False):
            _set_query_cache_headers(response)
        await response(scope, receive, send)

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    for callback in self.arc.startup:
                        result = callback()
                        if inspect.isawaitable(result):
                            await result
                except Exception as error:  # noqa: BLE001
                    await send({"type": "lifespan.startup.failed", "message": str(error)})
                    return
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                for callback in self.arc.shutdown:
                    result = callback()
                    if inspect.isawaitable(result):
                        await result
                await self.observables.close()
                await send({"type": "lifespan.shutdown.complete"})
                return

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        websocket = WebSocket(scope, receive, send)
        path = scope["path"].rstrip("/").lower()
        for route in self.arc.websocket_routes:
            if route.matches(path):
                await route.handler(websocket, self)
                return
        if path == "/.cratis/queries/ws":
            await self.observables.hub_websocket(websocket)
            return
        query = self.queries.get(path)
        if query is not None and query.is_observable:
            await self.observables.direct_websocket(websocket, query)
            return
        await websocket.close(code=1000)

    async def dispatch(self, request: Request) -> Response | None:
        method = request.method.upper()
        path = request.url.path
        lowered = path.rstrip("/").lower() or "/"

        for route in self.arc.http_routes:
            if route.matches(method, path):
                response = await route.handler(request, self)
                if response is not None:
                    return response

        if method == "POST" and lowered in self.commands:
            return await self.handle_command(request, self.commands[lowered], validate_only=False)
        if method == "POST" and lowered in self.validations:
            return await self.handle_command(request, self.validations[lowered], validate_only=True)
        if lowered in self.queries:
            query = self.queries[lowered]
            allowed = {"GET", "QUERY"} if self.arc.options.query_http_method else {"GET"}
            if query.options.http_method == "GET":
                allowed = {"GET"}
            if method in allowed:
                return await self.handle_query(request, query)
            return Response(status_code=405, headers={"Allow": ", ".join(sorted(allowed))})
        if lowered in self.commands or lowered in self.validations:
            return Response(status_code=405, headers={"Allow": "POST"})

        if lowered.startswith("/.cratis"):
            return await self.discovery(request, method, lowered)
        return None

    # -- commands -----------------------------------------------------------------------------------------------

    async def read_json(self, request: Request) -> tuple[bool, Any]:
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY_BYTES:
                return False, None
        if not body.strip():
            return True, {}
        try:
            return True, json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return False, None

    async def handle_command(self, request: Request, descriptor: CommandDescriptor, *, validate_only: bool) -> Response:
        context = await self.context_or_401(request)
        if isinstance(context, Response):
            return context
        ok, payload = await self.read_json(request)
        if not ok:
            result = CommandResult(correlation_id=context.correlation_id)
            decision = await self.arc.authorize(context, descriptor.authorization, descriptor.full_name, None)
            if not decision.allowed:
                result.is_authorized = False
                result.authorization_failure_reason = decision.reason
            else:
                result.validation_results.append(
                    ValidationResult.error("The request body could not be read", reason="malformedRequest")
                )
            return self.json(context, request, result.status, result.to_wire())
        result = await self.arc.command_pipeline.execute(descriptor, payload, context, validate_only=validate_only)
        return self.json(context, request, result.status, result.to_wire())

    # -- queries ------------------------------------------------------------------------------------------------

    async def query_request(
        self, request: Request, context: ArcContext
    ) -> tuple[dict[str, Any], dict[str, str], str | None]:
        """Arguments, reserved values and an error from a GET query string or a QUERY body."""
        if request.method.upper() == "QUERY":
            ok, body = await self.read_json(request)
            if not ok or not isinstance(body, dict):
                return {}, {}, "The request body could not be read"
            arguments = body.get("arguments") or {}
            paging = body.get("paging") or {}
            sorting = body.get("sorting") or {}
            if not isinstance(arguments, dict) or not isinstance(paging, dict) or not isinstance(sorting, dict):
                return {}, {}, "The request body could not be read"
            reserved: dict[str, Any] = {
                "page": paging.get("page"),
                "pagesize": paging.get("pageSize"),
                "sortby": sorting.get("field"),
                "sortdirection": sorting.get("direction"),
            }
            reserved.update({k.lower(): v for k, v in request.query_params.items() if k.lower().startswith("wait")})
            return arguments, {k: str(v) for k, v in reserved.items() if v is not None}, None
        reserved, arguments = split_query_string(request.query_params)
        return arguments, reserved, None

    async def handle_query(self, request: Request, descriptor: QueryDescriptor) -> Response:
        request.state._arc_query_request = True
        context = await self.context_or_401(request)
        if isinstance(context, Response):
            return context
        if lacks_caller_identity(descriptor, context.principal):
            denied = QueryResult(correlation_id=context.correlation_id)
            denied.is_authorized = False
            return self.json(context, request, denied.status, denied.to_wire())
        arguments, reserved, error = await self.query_request(request, context)
        query_context, direction_error = query_context_from(
            reserved.get("page"), reserved.get("pagesize"), reserved.get("sortby"), reserved.get("sortdirection")
        )
        error = error or direction_error
        if error:
            result = QueryResult(correlation_id=context.correlation_id)
            result.validation_results.append(ValidationResult.error(error, reason="malformedRequest"))
            return self.json(context, request, 400, result.to_wire())
        context.query = query_context

        if descriptor.is_observable:
            return await self.observables.http(request, descriptor, context, arguments, reserved, {})

        execution = await self.arc.query_pipeline.perform(descriptor, arguments, context)
        result = execution.result
        return self.json(context, request, result.status, result.to_wire())

    # -- discovery ----------------------------------------------------------------------------------------------

    async def discovery(self, request: Request, method: str, path: str) -> Response | None:
        if path == "/.cratis/me" and method == "GET":
            return await self.me(request)
        if path == SELECTABLE_ROUTE and method == "GET":
            return await selectable_route(request, self)
        if path in ("/.cratis/queries/sse", "/.cratis/queries/sse/subscribe", "/.cratis/queries/sse/unsubscribe"):
            return await self.observables.sse_hub(request, path, method)
        catalogs: dict[str, Callable[[], Any]] = {
            "/.cratis/commands": lambda: commands_catalog(self.arc),
            "/.cratis/queries": lambda: queries_catalog(self.arc),
            "/.cratis/identity-details/schema": lambda: identity_details_schema(self.arc),
            "/.cratis/structure": lambda: application_structure(self.arc),
            "/.cratis/authorization": lambda: authorization_manifest(self.arc),
        }
        per_user: dict[str, Callable[[ArcContext], Awaitable[Any]]] = {
            "/.cratis/users": self.users,
            "/.cratis/tenants": self.tenants,
            "/.cratis/context": self.development_context,
            LIST_ROUTE: list_rehearsals,
        }
        if method != "GET" or (path not in catalogs and path not in per_user):
            return None
        if self.arc.options.introspection_mode is False:
            return None
        context = await self.context_or_401(request)
        if isinstance(context, Response):
            return context
        denied = self.discovery_allowed(context)
        if denied is not None:
            return denied
        if path in catalogs:
            return self.json(context, request, 200, catalogs[path]())
        body = await per_user[path](context)
        return self.json(context, request, 200, body, **{"Cache-Control": "no-store, private", "Vary": "cookie"})

    async def users(self, context: ArcContext) -> list[Any]:
        from ..services import invoke

        result: list[Any] = []
        for provider in self.arc.identity.users:
            for user in await invoke(provider, context) or []:
                result.append(user.to_wire() if hasattr(user, "to_wire") else encode(user))
        return result

    async def tenants(self, context: ArcContext) -> list[Any]:
        from ..services import invoke

        result: list[Any] = []
        for provider in self.arc.identity.tenants:
            for tenant in await invoke(provider, context) or []:
                result.append(encode(tenant))
        return result

    async def development_context(self, context: ArcContext) -> dict[str, Any]:
        """How a development tool presents the selected tenant and user: the header that selects the tenant (``None``
        when something else does), whether the headers carry the identity, and the headers to send."""
        tenancy = self.arc.options.tenancy
        return {
            "tenantHeader": tenancy.header if tenancy.resolver == "header" and tenancy.header.strip() else None,
            "replaceIdentityHeaders": self.arc.identity.replace_identity_headers,
            "headers": [
                {"name": header.name, "value": header.value, "description": header.description}
                for header in self.arc.identity.headers
                if header.name.strip()
            ],
        }

    async def me(self, request: Request) -> Response | None:
        if self.arc.identity_provider is None:
            return None
        headers = {"Cache-Control": "no-store, private", "Vary": "cookie"}
        context = await self.context_or_401(request)
        if isinstance(context, Response):
            if context.status_code == 403:
                context.headers.update(headers)
                return context
            return Response(status_code=401, headers=headers)
        identity = await resolve_identity(self.arc.identity_provider, context)
        if identity.status != 200:
            response = Response(status_code=identity.status, headers=headers)
        else:
            body = identity.to_wire()
            body["rehearsal"] = context.rehearsal.name
            body["switching"] = (await switching_status(self.arc, context)).to_wire()
            response = self.json(context, request, 200, body, **headers)
        response.delete_cookie(".cratis-identity", path="/")
        return response


def create_app(arc: Arc, *, debug: bool = False) -> Starlette:
    """A Starlette application serving ``arc``."""
    host = ArcHost(arc)

    @asynccontextmanager
    async def lifespan(_: Starlette):  # type: ignore[no-untyped-def]
        for callback in arc.startup:
            result = callback()
            if inspect.isawaitable(result):
                await result
        try:
            yield
        finally:
            for callback in arc.shutdown:
                result = callback()
                if inspect.isawaitable(result):
                    await result
            await host.observables.close()

    app = Starlette(debug=debug, lifespan=lifespan)
    app.state.arc = arc
    app.state.arc_host = host

    async def asgi(scope: Scope, receive: Receive, send: Send) -> None:
        await host(scope, receive, send)

    app.mount("/", asgi)
    return app


def query_context(context: ArcContext) -> QueryContext:
    return context.query or QueryContext()


JSONResponse = JSONResponse
