# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Who may switch what a request runs in: the switching settings, the policy, the rehearsals a caller may select and
what ``/.cratis/me`` reports. Everything is off by default, so production is safe until the application opens it.

Selecting a rehearsal is gated like commands and queries are: availability first ("is it there for you"), then
authorization ("are you allowed"). Each rehearsal declares both; one with neither cannot be selected outside
Development. Availability overrides are only possible inside a rehearsal that declares who may use them.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from .model import OverridePermission, Rehearsal, RehearsalAccess, RehearsalGates

if TYPE_CHECKING:
    from ..application import Arc
    from ..context import ArcContext
    from .resolution import RehearsalRefusal

__all__ = [
    "FIXED",
    "NOT_ALLOWED",
    "SELECTABLE",
    "GatesSwitchingPolicy",
    "InvalidSwitchingConfiguration",
    "SelectableRehearsals",
    "SwitchingOptions",
    "SwitchingPolicy",
    "SwitchingStatus",
    "access_to",
    "is_selection_offered",
    "refusal_for",
    "selectable_rehearsals",
    "switching_status",
]

logger = logging.getLogger("cratis_arc.rehearsals")

SELECTABLE = "selectable"
FIXED = "fixed"
NOT_ALLOWED = "not-allowed"


@dataclass
class SwitchingOptions:
    """What callers may switch. Everything is off by default.

    Who may select a rehearsal, and who may override availability inside one, is declared on the rehearsal itself
    (:meth:`~cratis_arc.Arc.with_rehearsal`).

    Args:
        allow_tenant_switching: Callers may switch between the tenants they belong to.
        allow_rehearsal_switching: Callers may select a declared rehearsal (the application lock).
        rehearsal_roles: Deprecated: declare who may select a rehearsal on the rehearsal (availability/authorize).
            A comma-separated string or a list. Outside Development, a caller that passes the application lock and the
            rehearsal's own gates must also hold one of these roles. The roles only narrow, they never open a rehearsal.
        override_permission: Deprecated and ignored: it grants nothing, and a startup warning says so when it is set.
            Declare overrides on the rehearsal instead.
        override_roles: Deprecated and ignored: it grants nothing, and a startup warning says so when it is set.
            Declare overrides on the rehearsal instead.
    """

    allow_tenant_switching: bool = False
    allow_rehearsal_switching: bool = False
    rehearsal_roles: Sequence[str] | str | None = ()
    override_permission: OverridePermission | str | None = OverridePermission.NONE
    override_roles: Sequence[str] | str | None = ()


class InvalidSwitchingConfiguration(ValueError):
    """The switching settings cannot be used. ``rehearsal_roles`` restricts who may select a rehearsal, so a value that
    cannot be read stops the application instead of being dropped."""


def _read_roles(value: object) -> tuple[tuple[str, ...], bool]:
    """The roles of a setting and whether the value was malformed. ``None`` is unset; a string splits on ``,``;
    entries are trimmed and blanks dropped. Anything that is not a string or a list of strings is malformed."""
    if value is None:
        return (), False
    if isinstance(value, str):
        entries: Sequence[object] = value.split(",")
    elif isinstance(value, (list, tuple)):
        entries = list(value)
    else:
        return (), True
    malformed = any(not isinstance(entry, str) for entry in entries)
    return tuple(r.strip() for r in entries if isinstance(r, str) and r.strip()), malformed


def _rehearsal_roles(options: SwitchingOptions) -> tuple[str, ...]:
    roles, malformed = _read_roles(options.rehearsal_roles)
    if malformed:
        raise InvalidSwitchingConfiguration(
            "switching.rehearsal_roles must be a comma-separated string or a list of strings, "
            f"got {options.rehearsal_roles!r}"
        )
    return roles


def validate_switching_options(options: SwitchingOptions) -> None:
    """Refuse a ``rehearsal_roles`` that cannot be read, then warn once when the deprecated override settings are set:
    they are accepted but grant nothing."""
    _rehearsal_roles(options)
    permission = options.override_permission
    unreadable = False
    if permission is None or isinstance(permission, OverridePermission):
        set_permission = permission is not None and permission is not OverridePermission.NONE
    elif isinstance(permission, str):
        text = permission.strip().lower()
        set_permission = text not in ("", "none")
        unreadable = set_permission and OverridePermission.parse(text) is OverridePermission.NONE
    else:
        set_permission = unreadable = True
    roles, malformed_roles = _read_roles(options.override_roles)
    if set_permission or roles or malformed_roles:
        message = "Deprecated rehearsal override settings are ignored; declare overrides on the rehearsal instead"
        if unreadable:
            logger.warning("%s (the override permission %r could not be read)", message, permission)
        else:
            logger.warning(message)


@runtime_checkable
class SwitchingPolicy(Protocol):
    """Decides per caller whether it may select a rehearsal and how far it may override availability inside one.

    The application lock, :attr:`SwitchingOptions.allow_rehearsal_switching`, is checked before the policy is asked.
    Each method may be sync or async. The default is :class:`GatesSwitchingPolicy`.
    """

    def access_to(self, context: ArcContext, rehearsal: Rehearsal) -> RehearsalAccess | Awaitable[RehearsalAccess]: ...

    def override_permission_for(
        self, context: ArcContext, rehearsal: Rehearsal
    ) -> OverridePermission | Awaitable[OverridePermission]: ...


async def _await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class GatesSwitchingPolicy:
    """The default policy: evaluates the gates a rehearsal declares, availability first, then authorization.

    A caller may select a rehearsal when it is authenticated, the rehearsal is available to it and it satisfies the
    rehearsal's policy. Its audiences are evaluated as in production: tenant, user and system grants only, never the
    rehearsal's own preset or rehearsal-level grants, so a rehearsal cannot grant access to itself. A rehearsal that
    declares neither availability nor a policy cannot be selected. Overrides follow the same rules with the gates of
    :attr:`Rehearsal.overrides`.

    A Development host is open: every rehearsal is selectable and every caller may override availability both ways.
    """

    def __init__(self, arc: Arc) -> None:
        self.arc = arc

    async def access_to(self, context: ArcContext, rehearsal: Rehearsal) -> RehearsalAccess:
        if self.arc.options.is_development:
            return RehearsalAccess.SELECTABLE
        return await self._decide(context, rehearsal, rehearsal.access)

    async def override_permission_for(self, context: ArcContext, rehearsal: Rehearsal) -> OverridePermission:
        if self.arc.options.is_development:
            return OverridePermission.WIDEN
        overrides = rehearsal.overrides
        if overrides.permission is OverridePermission.NONE:
            return OverridePermission.NONE
        access = await self._decide(context, rehearsal, overrides.gates)
        return overrides.permission if access is RehearsalAccess.SELECTABLE else OverridePermission.NONE

    async def _decide(self, context: ArcContext, rehearsal: Rehearsal, gates: RehearsalGates) -> RehearsalAccess:
        from .model import PRODUCTION
        from .resolution import enter

        if not gates.is_declared or not context.principal.is_authenticated:
            return RehearsalAccess.FORBIDDEN
        # The gates are evaluated as in production: whatever they read must not see the rehearsal being decided.
        with enter(PRODUCTION):
            if gates.availability and not await self._is_available(context, rehearsal, gates):
                return RehearsalAccess.NOT_AVAILABLE
            if gates.policy is not None and not await self._is_authorized(context, rehearsal, gates):
                return RehearsalAccess.FORBIDDEN
        return RehearsalAccess.SELECTABLE

    async def _is_available(self, context: ArcContext, rehearsal: Rehearsal, gates: RehearsalGates) -> bool:
        availability = self.arc.features.get("availability")
        if availability is None:
            logger.warning(
                "The rehearsal '%s' is available for audiences, but the application does not use availability; "
                "nobody may select it",
                rehearsal.name,
            )
            return False
        return bool(await availability.is_available_to(context, gates.availability))

    async def _is_authorized(self, context: ArcContext, rehearsal: Rehearsal, gates: RehearsalGates) -> bool:
        from ..authorization import evaluate_policy

        policy = gates.policy
        if isinstance(policy, str):
            named = self.arc.authorization.policies.get(policy)
            if named is None:
                logger.warning(
                    "The rehearsal '%s' is authorized by the policy '%s', which is not added; nobody may select it",
                    rehearsal.name,
                    policy,
                )
                return False
            policy = named
        assert policy is not None
        try:
            decision = await evaluate_policy(policy, context, rehearsal)
        except Exception:  # noqa: BLE001 - a policy that fails allows nobody
            logger.exception("The policy of the rehearsal '%s' failed; the caller may not select it", rehearsal.name)
            return False
        return decision.allowed


async def refusal_for(arc: Arc, context: ArcContext, rehearsal: Rehearsal) -> RehearsalRefusal | None:
    """Why the caller may not select ``rehearsal``, or ``None`` when it may.

    The application lock is checked first, except on a Development host, which is always open. Then the policy decides.
    Outside Development, the configured ``rehearsal_roles`` narrow what the policy accepted: the caller must hold one of
    them. They never open a rehearsal the policy refused.
    """
    from .resolution import RehearsalRefusal

    if not arc.options.is_development and not arc.options.switching.allow_rehearsal_switching:
        return RehearsalRefusal.SWITCHING_NOT_ALLOWED
    access = await _await(arc.switching_policy.access_to(context, rehearsal))
    if access is RehearsalAccess.SELECTABLE:
        if arc.options.is_development:
            return None
        try:
            roles = _rehearsal_roles(arc.options.switching)
        except InvalidSwitchingConfiguration:
            # The restriction cannot be read, so nobody passes it: dropping it would fail open.
            logger.error("switching.rehearsal_roles cannot be read; every rehearsal selection is refused")
            return RehearsalRefusal.NOT_PERMITTED
        if roles and not any(context.principal.is_in_role(role) for role in roles):
            return RehearsalRefusal.NOT_PERMITTED
        return None
    return RehearsalRefusal.NOT_AVAILABLE if access is RehearsalAccess.NOT_AVAILABLE else RehearsalRefusal.NOT_PERMITTED


async def access_to(arc: Arc, context: ArcContext, rehearsal: Rehearsal) -> RehearsalAccess:
    """Whether the caller may select ``rehearsal`` and, when not, who to ask. A closed application lock is
    ``forbidden``: the application owner opens it."""
    from .resolution import RehearsalRefusal

    refusal = await refusal_for(arc, context, rehearsal)
    if refusal is None:
        return RehearsalAccess.SELECTABLE
    return RehearsalAccess.NOT_AVAILABLE if refusal is RehearsalRefusal.NOT_AVAILABLE else RehearsalAccess.FORBIDDEN


async def override_permission_in(arc: Arc, context: ArcContext, rehearsal: Rehearsal) -> OverridePermission:
    """How far the caller may override availability inside ``rehearsal``."""
    return OverridePermission.parse(await _await(arc.switching_policy.override_permission_for(context, rehearsal)))


def is_selection_offered(options: SwitchingOptions) -> bool:
    """Whether ``/.cratis/rehearsals/selectable`` is served: when rehearsal switching is allowed. Overrides are only
    possible inside a rehearsal, so they are confirmed with it."""
    return options.allow_rehearsal_switching


@dataclass(frozen=True)
class SelectableRehearsals:
    """What ``GET /.cratis/rehearsals/selectable`` answers. ``override_permission`` and ``refusal`` are for the
    rehearsal the caller asks about."""

    rehearsals: tuple[str, ...]
    override_permission: OverridePermission
    refusal: str | None = None

    def to_wire(self) -> dict[str, Any]:
        wire: dict[str, Any] = {
            "rehearsals": list(self.rehearsals),
            "overridePermission": self.override_permission.value,
        }
        if self.refusal is not None:
            wire["refusal"] = self.refusal
        return wire


async def selectable_rehearsals(arc: Arc, context: ArcContext, requested: str | None = None) -> SelectableRehearsals:
    """The rehearsals the caller may select, and for ``requested`` how far it may override availability inside it,
    or why it may not select it."""
    from .model import is_valid_rehearsal_name
    from .resolution import RehearsalRefusal

    selectable: list[str] = []
    refusals: dict[str, RehearsalRefusal] = {}
    for rehearsal in arc.rehearsals:
        refusal = await refusal_for(arc, context, rehearsal)
        if refusal is None:
            selectable.append(rehearsal.name)
        else:
            refusals[rehearsal.name] = refusal
    if requested is None or not requested.strip():
        return SelectableRehearsals(tuple(selectable), OverridePermission.NONE)
    definition = arc.rehearsals.get(requested) if is_valid_rehearsal_name(requested) else None
    if definition is None:
        return SelectableRehearsals(tuple(selectable), OverridePermission.NONE, RehearsalRefusal.UNDECLARED.wire)
    refused = refusals.get(definition.name)
    if refused is not None:
        return SelectableRehearsals(tuple(selectable), OverridePermission.NONE, refused.wire)
    return SelectableRehearsals(tuple(selectable), await override_permission_in(arc, context, definition))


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


async def switching_status(arc: Arc, context: ArcContext) -> SwitchingStatus:
    """What the caller can switch.

    * ``tenant``: ``selectable`` in Development or with ``allow_tenant_switching``, otherwise ``fixed``.
    * ``rehearsal``: ``fixed`` when none is declared; ``selectable`` when the caller may select one (always in
      Development); otherwise ``not-allowed``.
    * ``user``: ``selectable`` in Development only. User switching is never possible elsewhere.
    * ``overrides``: ``widen`` in Development; elsewhere the permission the request runs with inside a rehearsal,
      and ``none`` in production, which always runs as declared.
    """
    development = arc.options.is_development
    switching = arc.options.switching
    tenant = SELECTABLE if development or switching.allow_tenant_switching else FIXED
    user = SELECTABLE if development else FIXED
    if development:
        rehearsal = FIXED if len(arc.rehearsals) == 0 else SELECTABLE
        overrides = OverridePermission.WIDEN
    else:
        if len(arc.rehearsals) == 0:
            rehearsal = FIXED
        else:
            selectable = await selectable_rehearsals(arc, context)
            rehearsal = SELECTABLE if selectable.rehearsals else NOT_ALLOWED
        current = context.rehearsal
        overrides = current.override_permission if current.rehearsal is not None else OverridePermission.NONE
    return SwitchingStatus(tenant, rehearsal, user, overrides)
