# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Resolving the rehearsal of a request, once, after authentication.

A request asks for a rehearsal with ``x-cratis-rehearsal`` and carries its availability overrides in
``x-cratis-availability-overrides``:

* a Development host accepts both as sent, with the ``widen`` override permission;
* any other host accepts a rehearsal when the application allows rehearsal switching and its switching policy allows
  the caller, and applies the overrides as far as the policy's override permission goes.

A rehearsal that is not allowed is refused with ``403``; it is never silently run in production. The
``x-cratis-branch`` header is never read.
"""

from __future__ import annotations

import contextvars
import enum
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..auditing import AuditAction, AuditRecord, record_audit, tag_request
from .model import PRODUCTION, OverridePermission, RehearsalContext, RehearsalTrust, is_valid_rehearsal_name
from .switching import can_select, override_permission_for

if TYPE_CHECKING:
    from ..application import Arc
    from ..context import ArcContext, Principal

__all__ = [
    "AVAILABILITY_OVERRIDES_HEADER",
    "AVAILABILITY_OVERRIDE_PERMISSION_HEADER",
    "BRANCH_HEADER",
    "REHEARSAL_HEADER",
    "RehearsalRefusal",
    "RehearsalResolution",
    "admit",
    "current_rehearsal",
    "entered_rehearsal",
    "rehearsal_of",
    "resolve_rehearsal",
]

logger = logging.getLogger("cratis_arc.rehearsals")

REHEARSAL_HEADER = "x-cratis-rehearsal"
BRANCH_HEADER = "x-cratis-branch"
"""Never selectable from outside; Arc ignores it from callers."""
AVAILABILITY_OVERRIDES_HEADER = "x-cratis-availability-overrides"
AVAILABILITY_OVERRIDE_PERMISSION_HEADER = "x-cratis-availability-override-permission"
"""Written by AuthProxy under its forwarded identity proof; Arc for Python does not verify the proof and ignores it."""


class RehearsalRefusal(enum.Enum):
    """Why the rehearsal of a request was refused."""

    MALFORMED = "Malformed"
    """The header is sent more than once or is not a valid rehearsal name."""
    UNDECLARED = "Undeclared"
    """The application declares no rehearsal of that name."""
    SWITCHING_NOT_ALLOWED = "SwitchingNotAllowed"
    """The application lock, ``allow_rehearsal_switching``, is closed."""
    NOT_PERMITTED = "NotPermitted"
    """The switching policy does not allow the caller."""


@dataclass(frozen=True)
class RehearsalResolution:
    """The outcome of resolving a request: the context it runs in, or why it is refused."""

    context: RehearsalContext | None = None
    refusal: RehearsalRefusal | None = None
    requested: str | None = None
    overrides_dropped: bool = False

    @property
    def is_refused(self) -> bool:
        return self.refusal is not None


def _read(values: Sequence[str]) -> tuple[str | None, bool]:
    """The single, trimmed value of a header, and whether it is malformed (sent more than once)."""
    if len(values) == 0:
        return None, False
    if len(values) > 1:
        return None, True
    value = values[0].strip()
    return (value or None), False


def _accept(
    arc: Arc,
    name: str | None,
    overrides: str | None,
    permission: OverridePermission,
    trust: RehearsalTrust,
    dropped: bool,
) -> RehearsalResolution:
    rehearsal = None
    if name is not None:
        rehearsal = arc.rehearsals.get(name)
        if rehearsal is None:
            return RehearsalResolution(refusal=RehearsalRefusal.UNDECLARED, requested=name)
    if permission is OverridePermission.NONE and overrides is not None:
        overrides, dropped = None, True
    return RehearsalResolution(
        context=RehearsalContext(rehearsal, overrides, permission, trust), requested=name, overrides_dropped=dropped
    )


async def resolve_rehearsal(
    arc: Arc, rehearsal_values: Sequence[str], override_values: Sequence[str], principal: Principal
) -> RehearsalResolution:
    """Resolve what a request runs in from the values of its ``x-cratis-rehearsal`` and
    ``x-cratis-availability-overrides`` headers (every value, as sent) and its authenticated caller."""
    requested, malformed = _read(rehearsal_values)
    overrides, overrides_malformed = _read(override_values)
    if overrides_malformed:
        overrides = None
    if malformed or (requested is not None and not is_valid_rehearsal_name(requested)):
        return RehearsalResolution(refusal=RehearsalRefusal.MALFORMED, requested=requested)

    if arc.options.is_development:
        return _accept(
            arc, requested, overrides, OverridePermission.WIDEN, RehearsalTrust.DEVELOPMENT, overrides_malformed
        )

    permission = await override_permission_for(arc, principal)
    if requested is None:
        trust = RehearsalTrust.DEFAULT if overrides is None else RehearsalTrust.POLICY
        return _accept(arc, None, overrides, permission, trust, overrides_malformed)

    rehearsal = arc.rehearsals.get(requested)
    if rehearsal is None:
        return RehearsalResolution(refusal=RehearsalRefusal.UNDECLARED, requested=requested)
    if not arc.options.switching.allow_rehearsal_switching:
        return RehearsalResolution(refusal=RehearsalRefusal.SWITCHING_NOT_ALLOWED, requested=requested)
    if not await can_select(arc, principal, rehearsal):
        return RehearsalResolution(refusal=RehearsalRefusal.NOT_PERMITTED, requested=requested)
    return _accept(arc, rehearsal.name, overrides, permission, RehearsalTrust.POLICY, overrides_malformed)


def _subject(principal: Principal) -> str | None:
    return (principal.id or principal.name or None) if principal.is_authenticated else None


async def admit(arc: Arc, resolution: RehearsalResolution, context: ArcContext, path: str) -> bool:
    """Admit a resolved request: log dropped overrides and refusals, tag the span and audit a non-default context.

    Returns whether the request may continue; a refused one is answered with ``403``.
    """
    if resolution.overrides_dropped:
        logger.info("The availability overrides of a request to %s were dropped", path)
    if resolution.context is None:
        # Only a valid name is logged, so a caller cannot write arbitrary text into the logs.
        name = resolution.requested if is_valid_rehearsal_name(resolution.requested) else None
        logger.warning(
            "The rehearsal '%s' was refused for %s: %s",
            name,
            path,
            resolution.refusal.value if resolution.refusal else "",
        )
        return False
    rehearsal = resolution.context
    tag_request(context.tenant_id, rehearsal.name, rehearsal.is_non_default)
    if not rehearsal.is_non_default:
        return True
    subject = _subject(context.principal)
    if rehearsal.rehearsal is not None and rehearsal.trust in (RehearsalTrust.DEVELOPMENT, RehearsalTrust.POLICY):
        await record_audit(
            arc,
            AuditRecord(
                AuditAction.NON_DEFAULT_CONTEXT_ACCEPTED,
                subject,
                context.tenant_id,
                rehearsal.name,
                rehearsal.trust.value,
            ),
        )
    if rehearsal.availability_overrides is not None and rehearsal.override_permission is not OverridePermission.NONE:
        await record_audit(
            arc,
            AuditRecord(
                AuditAction.AVAILABILITY_OVERRIDES_USED,
                subject,
                context.tenant_id,
                rehearsal.name,
                rehearsal.override_permission.value,
            ),
        )
    return True


_entered: contextvars.ContextVar[RehearsalContext | None] = contextvars.ContextVar("cratis_arc_rehearsal", default=None)


def entered_rehearsal() -> RehearsalContext | None:
    """The rehearsal entered in code with :meth:`~cratis_arc.Arc.enter_rehearsal` on this task, if any."""
    return _entered.get()


@contextmanager
def enter(context: RehearsalContext) -> Iterator[RehearsalContext]:
    """Run the block in ``context``: work outside requests, such as a reactor handling an event of a rehearsal."""
    token = _entered.set(context)
    try:
        yield context
    finally:
        _entered.reset(token)


def rehearsal_of(context: ArcContext | None) -> RehearsalContext:
    """What ``context`` runs in: a rehearsal entered in code wins, then the context's own, then production."""
    entered = _entered.get()
    if entered is not None:
        return entered
    return context.rehearsal if context is not None else PRODUCTION


def current_rehearsal() -> RehearsalContext:
    """What the current work runs in: the entered rehearsal, the current operation's, or production."""
    from ..context import current_context

    return rehearsal_of(current_context())
