# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Identity: ``/.cratis/me``, application identity details, and development users and tenants for Lens.

The identity is always derived from the authenticated principal of the request; no cookie sent by the client is
read as input.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from .context import Principal
from .wire import encode

if TYPE_CHECKING:
    from .context import ArcContext

__all__ = [
    "DevelopmentTenant",
    "DevelopmentUser",
    "IdentityContext",
    "IdentityDetails",
    "IdentityDetailsProvider",
    "TenantsProvider",
    "UsersProvider",
    "identity_details_provider",
]


@dataclass(frozen=True)
class IdentityContext:
    """What an identity details provider receives: the caller, the tenant and the operation context."""

    principal: Principal
    tenant_id: str
    context: ArcContext

    @property
    def id(self) -> str:
        return self.principal.id

    @property
    def name(self) -> str:
        return self.principal.name

    @property
    def roles(self) -> tuple[str, ...]:
        return self.principal.roles


@dataclass
class IdentityDetails:
    """The details of a signed-in user; ``is_user_authorized=False`` makes ``/.cratis/me`` answer 403.

    Optional ``roles`` are displayed in the identity response only, not used for authorization.
    """

    details: Any = None
    is_user_authorized: bool = True
    roles: Sequence[str] | None = None


class IdentityDetailsProvider(Protocol):
    async def provide(self, context: IdentityContext) -> IdentityDetails | Any: ...


@dataclass
class _ProviderRegistration:
    function: Callable[..., Any]
    details_type: Any = None


_PROVIDERS: list[_ProviderRegistration] = []


def identity_details_provider(function: Callable[..., Any] | None = None, /, *, details: Any = None) -> Any:
    """Declare the function that supplies identity details; at most one per application.

    The function receives an :class:`IdentityContext` (and any services it asks for) and returns the details, or
    an :class:`IdentityDetails`. ``details`` names the type for ``/.cratis/identity-details/schema`` and proxies;
    it defaults to the return annotation.
    """

    def decorate(target: Callable[..., Any]) -> Callable[..., Any]:
        details_type = details
        if details_type is None:
            from .types import resolved_signature

            _, hints = resolved_signature(target)
            details_type = hints.get("return")
            if details_type is IdentityDetails:
                details_type = None
        target.__arc_identity_provider__ = True  # type: ignore[attr-defined]
        _PROVIDERS.append(_ProviderRegistration(target, details_type))
        return target

    return decorate(function) if function is not None else decorate


def registered_identity_providers() -> list[_ProviderRegistration]:
    return list(_PROVIDERS)


@dataclass(frozen=True)
class DevelopmentUser:
    """A user a development tool can sign in as. Not authentication."""

    id: str
    name: str
    roles: Sequence[str] = ()
    claims: Sequence[tuple[str, str]] = ()
    identity_provider: str = "aad"
    details: Any = None

    def to_wire(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "roles": list(self.roles),
            "claims": [{"type": t, "value": v} for t, v in self.claims],
            "identityProvider": self.identity_provider,
            "microsoftIdentity": {
                "identityProvider": self.identity_provider,
                "userId": self.id,
                "userDetails": self.name,
                "userRoles": list(self.roles),
                "claims": [{"typ": t, "val": v} for t, v in self.claims],
            },
            "details": encode(self.details),
        }


@dataclass(frozen=True)
class DevelopmentTenant:
    id: str
    name: str


@dataclass(frozen=True)
class DevelopmentHeader:
    """An HTTP header a development tool such as Lens sends with the selected user and tenant.

    ``value`` may use variables the tool fills from the selected user and tenant, such as ``{user.id}``,
    ``{user.name}``, ``{user.roles}``, ``{user.claims.org_id}`` and ``{tenant.id}``. A header the tool cannot fill is
    left out, and the developer can override each value in the tool.
    """

    name: str
    value: str = ""
    description: str = ""


UsersProvider = Callable[..., Sequence[DevelopmentUser] | Any]
TenantsProvider = Callable[..., Sequence[DevelopmentTenant] | Any]


@dataclass
class IdentityResult:
    principal: Principal
    details: Any = None
    is_authorized: bool = True
    status: int = 200
    details_roles: Sequence[str] | None = None

    def to_wire(self) -> dict[str, Any]:
        roles = list(self.principal.roles)
        if self.is_authorized:
            roles = _response_roles(self.principal.roles, self.details_roles)
        return {
            "id": self.principal.id,
            "name": self.principal.name,
            "isAuthenticated": self.principal.is_authenticated,
            "isAuthorized": self.is_authorized,
            "roles": roles,
            "details": encode(self.details) if self.details is not None else {},
        }


def _response_roles(principal_roles: Sequence[str], details_roles: Sequence[str] | None) -> list[str]:
    # .NET ordinal equality and ordering compare UTF-16 code units. Unlike Python, .NET does not
    # consider U+001C through U+001F whitespace.
    ordinal_roles = {
        role.encode("utf-16-be", errors="surrogatepass")
        for role in (*principal_roles, *(details_roles or ()))
        if role and (not role.isspace() or any("\x1c" <= char <= "\x1f" for char in role))
    }
    return [role.decode("utf-16-be", errors="surrogatepass") for role in sorted(ordinal_roles)]


async def resolve_identity(provider: _ProviderRegistration | None, context: ArcContext) -> IdentityResult:
    """Resolve ``/.cratis/me`` for the caller of ``context``."""
    principal = context.principal
    if not principal.is_authenticated:
        return IdentityResult(principal, status=401, is_authorized=False)
    if provider is None:
        return IdentityResult(principal)
    from .services import invoke

    identity = IdentityContext(principal=principal, tenant_id=context.tenant_id, context=context)
    value = await invoke(provider.function, context, by_type={IdentityContext: identity})
    if inspect.isawaitable(value):  # pragma: no cover
        value = await value
    if isinstance(value, IdentityDetails):
        if not value.is_user_authorized:
            return IdentityResult(principal, value.details, is_authorized=False, status=403)
        return IdentityResult(principal, value.details, details_roles=value.roles)
    return IdentityResult(principal, value)


@dataclass
class IdentitySettings:
    users: list[UsersProvider] = field(default_factory=list)
    tenants: list[TenantsProvider] = field(default_factory=list)
    headers: list[DevelopmentHeader] = field(default_factory=list)
    replace_identity_headers: bool = False
