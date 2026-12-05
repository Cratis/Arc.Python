# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Demonstration only: turns the sign-in and tenant cookies the web app sets into the headers Arc reads.

A WebSocket handshake and an EventSource can send cookies but not custom headers, so the web app keeps the
sign-in (``x-ms-client-principal``, the base64 client principal JSON) and the tenant (``x-cratis-tenant-id``) in
cookies as well. An explicit header wins over a cookie. In a real application an ingress or a session layer does
this, and nothing a client can set freely is trusted as an identity; Arc trusts these headers in Development only.
"""

from __future__ import annotations

import base64
import binascii
import json
from http.cookies import SimpleCookie

from starlette.types import ASGIApp, Receive, Scope, Send

PRINCIPAL = "x-ms-client-principal"
TENANT = "x-cratis-tenant-id"


class CookieIdentity:
    """ASGI middleware copying the demo cookies into request headers, for HTTP and WebSocket requests."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            scope = dict(scope, headers=_with_cookie_headers(scope["headers"]))
        await self.app(scope, receive, send)


def _with_cookie_headers(headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    present = {name.lower() for name, _ in headers}
    cookie = SimpleCookie()
    for name, value in headers:
        if name.lower() == b"cookie":
            cookie.load(value.decode("latin-1"))
    added: list[tuple[bytes, bytes]] = []
    for header in (PRINCIPAL, TENANT):
        morsel = cookie.get(header)
        if morsel is not None and morsel.value and header.encode() not in present:
            added.append((header.encode(), morsel.value.encode("latin-1")))
    principal = next((value for name, value in [*headers, *added] if name.lower() == PRINCIPAL.encode()), None)
    if principal is not None:
        added.extend(_identity_headers(principal, present))
    return [*headers, *added]


def _identity_headers(principal: bytes, present: set[bytes]) -> list[tuple[bytes, bytes]]:
    """The id and name headers, from the principal itself."""
    try:
        document = json.loads(base64.b64decode(principal))
    except (binascii.Error, ValueError):
        return []
    headers = []
    for header, key in ((b"x-ms-client-principal-id", "userId"), (b"x-ms-client-principal-name", "userDetails")):
        value = document.get(key) if isinstance(document, dict) else None
        if isinstance(value, str) and header not in present:
            headers.append((header, value.encode("utf-8")))
    return headers
