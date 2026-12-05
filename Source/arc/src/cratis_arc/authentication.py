# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Authentication: a chain of handlers decides who the caller is.

Handlers run in order; the first that recognizes the request decides. *Authenticated* supplies the principal and
stops the chain; *failed* is terminal and surfaces as a generic 401; *anonymous* lets later handlers try.

:class:`ForwardedIdentityHandler` reads the ``x-ms-client-principal`` headers that Azure Container Apps, Azure App
Service and Cratis Lens send. Unsigned forwarded headers authenticate nothing unless the application opts in
(``ArcOptions.trust_forwarded_identity_headers``), and only behind ingress that strips them from clients.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from .context import ANONYMOUS, Claim, Principal

__all__ = [
    "AuthenticationHandler",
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
    headers: Mapping[str, str]
    cookies: Mapping[str, str]
    query: Mapping[str, str]
    path: str
    method: str


@dataclass(frozen=True)
class AuthenticationResult:
    outcome: Literal["authenticated", "failed", "anonymous"]
    principal: Principal = ANONYMOUS
    reason: str = ""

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

    Requests without the headers are anonymous; a header that cannot be decoded fails authentication.
    """

    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult:
        encoded = request.headers.get("x-ms-client-principal")
        user_id = request.headers.get("x-ms-client-principal-id", "")
        name = request.headers.get("x-ms-client-principal-name", "")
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
        if not principal.is_authenticated:
            return AuthenticationResult.anonymous()
        return AuthenticationResult.authenticated(principal)


async def authenticate(handlers: list[AuthenticationHandler], request: AuthenticationRequest) -> AuthenticationResult:
    """Run the handler chain."""
    for handler in handlers:
        result = await handler.authenticate(request)
        if result.outcome in ("authenticated", "failed"):
            return result
    return AuthenticationResult.anonymous()
