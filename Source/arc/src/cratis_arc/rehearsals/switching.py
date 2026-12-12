# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Who may switch what a request runs in: the switching settings, the policy, the rehearsals a caller may select and
what ``/.cratis/me`` reports. Everything is off by default, so production is safe until the application opens it."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from .model import OverridePermission, Rehearsal

if TYPE_CHECKING:
    from ..application import Arc
    from ..context import Principal

__all__ = [
    "FIXED",
    "NOT_ALLOWED",
    "SELECTABLE",
    "RolesSwitchingPolicy",
    "SelectableRehearsals",
    "SwitchingOptions",
    "SwitchingPolicy",
    "SwitchingStatus",
    "is_selection_offered",
    "override_permission_for",
    "selectable_rehearsals",
    "switching_status",
]

SELECTABLE = "selectable"
FIXED = "fixed"
NOT_ALLOWED = "not-allowed"


def _roles(value: Sequence[str] | str) -> tuple[str, ...]:
    items = value.split(",") if isinstance(value, str) else list(value)
    return tuple(r.strip() for r in items if isinstance(r, str) and r.strip())


@dataclass
class SwitchingOptions:
    """What callers may switch. Everything is off by default.

    Args:
        allow_tenant_switching: Callers may switch between the tenants they belong to.
        allow_rehearsal_switching: Callers may select a declared rehearsal (the application lock).
        rehearsal_roles: Roles a caller needs to select a rehearsal; empty lets every authenticated caller select one.
            A comma-separated string is accepted too.
        override_permission: How far callers may override availability: ``none``, ``narrow`` (switch off only) or
            ``widen`` (switch on and off).
        override_roles: Roles a caller needs to get ``override_permission``; empty gives it to every authenticated
            caller.
    """

    allow_tenant_switching: bool = False
    allow_rehearsal_switching: bool = False
    rehearsal_roles: Sequence[str] | str = field(default=())
    override_permission: OverridePermission | str = OverridePermission.NONE
    override_roles: Sequence[str] | str = field(default=())

    @property
    def permission(self) -> OverridePermission:
        return OverridePermission.parse(self.override_permission)


@runtime_checkable
class SwitchingPolicy(Protocol):
    """Decides per caller whether it may select a rehearsal and how far it may override availability.

    The application lock, :attr:`SwitchingOptions.allow_rehearsal_switching`, is checked before the policy is asked.
    Each method may be sync or async.
    """

    def can_select_rehearsal(self, principal: Principal, rehearsal: Rehearsal) -> bool | Awaitable[bool]: ...

    def override_permission_for(self, principal: Principal) -> OverridePermission | Awaitable[OverridePermission]: ...


class RolesSwitchingPolicy:
    """The default policy: authenticated callers in the configured roles, from :class:`SwitchingOptions`."""

    def __init__(self, options: SwitchingOptions) -> None:
        self.options = options

    def can_select_rehearsal(self, principal: Principal, rehearsal: Rehearsal) -> bool:
        return self.options.allow_rehearsal_switching and _in_any_role(principal, self.options.rehearsal_roles)

    def override_permission_for(self, principal: Principal) -> OverridePermission:
        if _in_any_role(principal, self.options.override_roles):
            return self.options.permission
        return OverridePermission.NONE


def _in_any_role(principal: Principal, roles: Sequence[str] | str) -> bool:
    if not principal.is_authenticated:
        return False
    required = _roles(roles)
    return not required or any(principal.is_in_role(role) for role in required)


async def _await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


async def can_select(arc: Arc, principal: Principal, rehearsal: Rehearsal) -> bool:
    """Whether the caller may select ``rehearsal``: the application lock is open and the policy allows the caller."""
    if not arc.options.switching.allow_rehearsal_switching:
        return False
    return bool(await _await(arc.switching_policy.can_select_rehearsal(principal, rehearsal)))


async def override_permission_for(arc: Arc, principal: Principal) -> OverridePermission:
    """How far the policy lets the caller override availability; ``NONE`` for an anonymous caller."""
    if not principal.is_authenticated:
        return OverridePermission.NONE
    return OverridePermission.parse(await _await(arc.switching_policy.override_permission_for(principal)))


def is_selection_offered(options: SwitchingOptions) -> bool:
    """Whether ``/.cratis/rehearsals/selectable`` is served: rehearsal switching or an override permission is on."""
    return options.allow_rehearsal_switching or options.permission is not OverridePermission.NONE


@dataclass(frozen=True)
class SelectableRehearsals:
    """What ``GET /.cratis/rehearsals/selectable`` answers."""

    rehearsals: tuple[str, ...]
    override_permission: OverridePermission

    def to_wire(self) -> dict[str, Any]:
        return {"rehearsals": list(self.rehearsals), "overridePermission": self.override_permission.value}


async def selectable_rehearsals(arc: Arc, principal: Principal) -> SelectableRehearsals:
    """The rehearsals the caller may select and how far it may override availability."""
    selectable: list[str] = []
    if arc.options.switching.allow_rehearsal_switching and principal.is_authenticated:
        for rehearsal in arc.rehearsals:
            if await can_select(arc, principal, rehearsal):
                selectable.append(rehearsal.name)
    return SelectableRehearsals(tuple(selectable), await override_permission_for(arc, principal))


@dataclass(frozen=True)
class SwitchingStatus:
    """What the caller can switch, as ``/.cratis/me`` reports it in ``switching``.

    ``tenant``, ``rehearsal`` and ``user`` are ``selectable``, ``fixed`` or ``not-allowed``; ``overrides`` is the
    caller's override permission.
    """

    tenant: str
    rehearsal: str
    user: str
    overrides: OverridePermission

    def to_wire(self) -> dict[str, str]:
        return {
            "tenant": self.tenant,
            "rehearsal": self.rehearsal,
            "user": self.user,
            "overrides": self.overrides.value,
        }


async def switching_status(arc: Arc, principal: Principal) -> SwitchingStatus:
    """What the caller can switch.

    * ``tenant``: ``selectable`` in Development or with ``allow_tenant_switching``, otherwise ``fixed``.
    * ``rehearsal``: ``fixed`` when none is declared; ``selectable`` when the caller may select one (always in
      Development); otherwise ``not-allowed``.
    * ``user``: ``selectable`` in Development only. User switching is never possible elsewhere.
    * ``overrides``: the caller's override permission; ``widen`` in Development.
    """
    development = arc.options.is_development
    switching = arc.options.switching
    tenant = SELECTABLE if development or switching.allow_tenant_switching else FIXED
    user = SELECTABLE if development else FIXED
    if development:
        rehearsal = FIXED if len(arc.rehearsals) == 0 else SELECTABLE
        overrides = OverridePermission.WIDEN
    else:
        selectable = await selectable_rehearsals(arc, principal)
        if len(arc.rehearsals) == 0:
            rehearsal = FIXED
        else:
            rehearsal = SELECTABLE if selectable.rehearsals else NOT_ALLOWED
        overrides = selectable.override_permission
    return SwitchingStatus(tenant, rehearsal, user, overrides)
