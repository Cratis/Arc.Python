# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Resolving the rehearsal of a request, once, after authentication.

A request asks for a rehearsal with ``x-cratis-rehearsal`` and carries its availability overrides in
``x-cratis-availability-overrides``:

* a Development host accepts both as sent, with the ``widen`` override permission;
* behind AuthProxy (``ArcOptions.forwarded_identity``), only what a verified ``v3`` forwarded identity proof covers
  is accepted: the rehearsal, the overrides and their permission AuthProxy confirmed with the application. A
  rehearsal header no proof covers is refused as ``not-proven``;
* any other host accepts a rehearsal when the application allows rehearsal switching, the rehearsal is available to
  the caller and the caller satisfies its policy. Overrides apply only inside a rehearsal that lets the caller use
  them, as far as its permission goes; production always runs as declared.

An on-behalf session (a principal with an actor) is pinned like its tenant: it runs in the rehearsal a verified proof
carries, otherwise in production, and a rehearsal or overrides it asks for itself are refused as ``not-proven``, on a
Development host too.

A rehearsal that is not allowed is refused with ``403`` and a body saying why (``{"refusal": "not-available"}``);
it is never silently run in production. The ``x-cratis-branch`` header is never read.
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
from .switching import override_permission_in, refusal_for

if TYPE_CHECKING:
    from ..application import Arc
    from ..context import ArcContext, Principal
    from ..forwarded_identity import ForwardedRehearsalProof

__all__ = [
    "AVAILABILITY_OVERRIDES_HEADER",
    "AVAILABILITY_OVERRIDE_PERMISSION_HEADER",
    "BRANCH_HEADER",
    "EXPECTED_REHEARSAL_HEADER",
    "PRODUCTION_WIRE",
    "REHEARSAL_HEADER",
    "REHEARSAL_MISMATCH",
    "RehearsalRefusal",
    "RehearsalResolution",
    "admit",
    "current_rehearsal",
    "detached_context",
    "entered_rehearsal",
    "expected_rehearsal_mismatch",
    "rehearsal_of",
    "resolve_rehearsal",
]

logger = logging.getLogger("cratis_arc.rehearsals")

REHEARSAL_HEADER = "x-cratis-rehearsal"
EXPECTED_REHEARSAL_HEADER = "x-cratis-expected-rehearsal"
"""The rehearsal a client's page loaded in: a rehearsal name, or :data:`PRODUCTION_WIRE`. It never selects a rehearsal;
a request whose expectation differs from the rehearsal it runs in is refused with ``409``."""
PRODUCTION_WIRE = "production"
"""Production on the wire: in :data:`EXPECTED_REHEARSAL_HEADER` and as the effective rehearsal of a mismatch."""
REHEARSAL_MISMATCH = "rehearsal-mismatch"
"""The refusal of a request whose expected rehearsal differs from the one it runs in."""
BRANCH_HEADER = "x-cratis-branch"
"""Never selectable from outside; Arc ignores it from callers."""
AVAILABILITY_OVERRIDES_HEADER = "x-cratis-availability-overrides"
AVAILABILITY_OVERRIDE_PERMISSION_HEADER = "x-cratis-availability-override-permission"
"""Written by AuthProxy under its forwarded identity proof; read only through a verified ``v3`` proof."""


class RehearsalRefusal(enum.Enum):
    """Why the rehearsal of a request was refused. :attr:`wire` is what the ``403`` body and the confirmation
    endpoint say."""

    MALFORMED = "Malformed"
    """The header is sent more than once or is not a valid rehearsal name."""
    UNDECLARED = "Undeclared"
    """The application declares no rehearsal of that name."""
    SWITCHING_NOT_ALLOWED = "SwitchingNotAllowed"
    """The application lock, ``allow_rehearsal_switching``, is closed."""
    NOT_PERMITTED = "NotPermitted"
    """The caller does not satisfy the rehearsal's policy, or the rehearsal declares no gate: ask the application
    owner."""
    NOT_AVAILABLE = "NotAvailable"
    """The rehearsal is not available to the caller: ask the operator."""
    NOT_PROVEN = "NotProven"
    """Behind AuthProxy, no verified forwarded identity proof covers the rehearsal header."""

    @property
    def wire(self) -> str:
        """``not-available``, ``forbidden``, ``switching-not-allowed``, ``not-proven`` or ``undeclared`` (also for a
        malformed header)."""
        return _WIRE[self]


_WIRE = {
    RehearsalRefusal.MALFORMED: "undeclared",
    RehearsalRefusal.UNDECLARED: "undeclared",
    RehearsalRefusal.SWITCHING_NOT_ALLOWED: "switching-not-allowed",
    RehearsalRefusal.NOT_PERMITTED: "forbidden",
    RehearsalRefusal.NOT_AVAILABLE: "not-available",
    RehearsalRefusal.NOT_PROVEN: "not-proven",
}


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
    arc: Arc,
    rehearsal_values: Sequence[str],
    override_values: Sequence[str],
    context: ArcContext,
    proof: ForwardedRehearsalProof | None = None,
) -> RehearsalResolution:
    """Resolve what a request runs in from the values of its ``x-cratis-rehearsal`` and
    ``x-cratis-availability-overrides`` headers (every value, as sent), its context (the authenticated caller and the
    tenant, still in production) and what a verified forwarded identity proof covers."""
    requested, malformed = _read(rehearsal_values)
    overrides, overrides_malformed = _read(override_values)
    if overrides_malformed:
        overrides = None
    if malformed or (requested is not None and not is_valid_rehearsal_name(requested)):
        return RehearsalResolution(refusal=RehearsalRefusal.MALFORMED, requested=requested)

    if proof is not None:
        wire = {p.value: p for p in OverridePermission}
        permission = wire.get(proof.availability_override_permission or "", OverridePermission.NONE)
        proven = proof.rehearsal is not None or proof.availability_overrides is not None
        trust = RehearsalTrust.PROOF if proven else RehearsalTrust.DEFAULT
        return _accept(arc, proof.rehearsal, proof.availability_overrides, permission, trust, overrides_malformed)

    if context.principal.actor is not None:
        # On-behalf sessions pin the rehearsal: only what AuthProxy's proof carries, never what the session asks for.
        if requested is not None:
            return RehearsalResolution(refusal=RehearsalRefusal.NOT_PROVEN, requested=requested)
        dropped = overrides is not None or overrides_malformed
        return _accept(arc, None, None, OverridePermission.NONE, RehearsalTrust.DEFAULT, dropped)

    if arc.options.is_development:
        return _accept(
            arc, requested, overrides, OverridePermission.WIDEN, RehearsalTrust.DEVELOPMENT, overrides_malformed
        )

    if arc.options.forwarded_identity is not None:
        # Behind AuthProxy only what the proof covers is trusted. AuthProxy strips these headers from callers.
        if requested is not None:
            return RehearsalResolution(refusal=RehearsalRefusal.NOT_PROVEN, requested=requested)
        dropped = overrides is not None or overrides_malformed
        return _accept(arc, None, None, OverridePermission.NONE, RehearsalTrust.DEFAULT, dropped)

    if requested is None:
        # Production always runs as declared: overrides are only possible inside a rehearsal.
        dropped = overrides is not None or overrides_malformed
        return _accept(arc, None, None, OverridePermission.NONE, RehearsalTrust.DEFAULT, dropped)

    rehearsal = arc.rehearsals.get(requested)
    if rehearsal is None:
        return RehearsalResolution(refusal=RehearsalRefusal.UNDECLARED, requested=requested)
    refusal = await refusal_for(arc, context, rehearsal)
    if refusal is not None:
        return RehearsalResolution(refusal=refusal, requested=requested)
    permission = await override_permission_in(arc, context, rehearsal)
    return _accept(arc, rehearsal.name, overrides, permission, RehearsalTrust.POLICY, overrides_malformed)


def _subject(principal: Principal) -> str | None:
    return (principal.id or principal.name or None) if principal.is_authenticated else None


def expected_rehearsal_mismatch(expected_values: Sequence[str], context: RehearsalContext) -> str | None:
    """The effective rehearsal (its name, or :data:`PRODUCTION_WIRE`) when the ``x-cratis-expected-rehearsal`` values of
    a request (every value, as sent) do not match it, or ``None`` when the request may run, as Arc on .NET decides.

    Absent means the client made no claim. Anything else that is not exactly the effective rehearsal, ignoring case and
    surrounding whitespace, is a mismatch, a repeated or empty header included: the client asked for a guarantee, so a
    value Arc cannot honour must not run silently."""
    effective = context.name or PRODUCTION_WIRE
    if not expected_values:
        return None
    if len(expected_values) == 1 and expected_values[0].strip().lower() == effective.lower():
        return None
    return effective


async def admit(arc: Arc, resolution: RehearsalResolution, context: ArcContext, path: str) -> bool:
    """Admit a resolved request: log dropped overrides and refusals, tag the span and audit a non-default context or
    a refused rehearsal.

    Returns whether the request may continue; a refused one is answered with ``403``.
    """
    if resolution.overrides_dropped:
        logger.info("The availability overrides of a request to %s were dropped", path)
    if resolution.context is None:
        # Only a valid name is logged, so a caller cannot write arbitrary text into the logs.
        name = resolution.requested if is_valid_rehearsal_name(resolution.requested) else None
        refusal = resolution.refusal
        logger.warning("The rehearsal '%s' was refused for %s: %s", name, path, refusal.value if refusal else "")
        # An anonymous caller or a header that cannot name a rehearsal could otherwise write arbitrary entries into
        # the audit trail.
        if refusal is not None and refusal is not RehearsalRefusal.MALFORMED and context.principal.is_authenticated:
            await record_audit(
                arc,
                AuditRecord(
                    AuditAction.REHEARSAL_SELECTION_REFUSED,
                    _subject(context.principal),
                    context.tenant_id,
                    name,
                    refusal=refusal.wire,
                ),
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


def detached_context(rehearsal: RehearsalContext) -> contextvars.Context:
    """A copy of the current context with no current operation or command and ``rehearsal`` entered, for work that
    outlives the operation that starts it, such as the reactors of an event store opened during a request.

    Run a task in it with ``asyncio.create_task(work, context=detached_context(rehearsal))``; the tasks that task
    starts run in it too.
    """
    from ..context import mask_command_scope, set_current_context

    context = contextvars.copy_context()

    def prepare() -> None:
        set_current_context(None)
        mask_command_scope()
        _entered.set(rehearsal)

    context.run(prepare)
    return context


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
