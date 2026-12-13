# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Auditing: switching what a request runs in is recorded through an :class:`Audit`.

The default, :class:`LoggingAudit`, writes a structured log entry in the ``audit`` logger at information level, with
the action as its event id, and a ``cratis.audit`` event on the current OpenTelemetry span when OpenTelemetry is
installed. Register another with ``arc.use_audit(...)``; the Arc Chronicle package also appends an event per action.
"""

from __future__ import annotations

import enum
import inspect
import logging
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from .application import Arc

__all__ = [
    "ACTION_ATTRIBUTE",
    "AUDIT_LOGGER",
    "REFUSAL_ATTRIBUTE",
    "REHEARSAL_ATTRIBUTE",
    "SELECTION_ELEVATED_ATTRIBUTE",
    "SPAN_EVENT",
    "TENANT_ATTRIBUTE",
    "Audit",
    "AuditAction",
    "AuditRecord",
    "LoggingAudit",
    "current_span",
    "record_audit",
    "tag_request",
]

AUDIT_LOGGER = "audit"
"""The logger (category) audited actions are written to."""
SPAN_EVENT = "cratis.audit"
TENANT_ATTRIBUTE = "cratis.tenant"
REHEARSAL_ATTRIBUTE = "cratis.rehearsal"
SELECTION_ELEVATED_ATTRIBUTE = "cratis.selection.elevated"
ACTION_ATTRIBUTE = "cratis.audit.action"
REFUSAL_ATTRIBUTE = "cratis.audit.refusal"

MESSAGE = "Audit %s: subject '%s', tenant '%s', rehearsal '%s', refusal '%s', %s"


class AuditAction(enum.IntEnum):
    """An audited action. The value is its stable event id, the same as in Arc on .NET."""

    REHEARSAL_SELECTION_CONFIRMED = 9100
    """AuthProxy confirms a selection with ``purpose=select`` and the caller may select the rehearsal."""
    REHEARSAL_SELECTION_REFUSED = 9101
    """AuthProxy confirms a selection with ``purpose=select`` and the caller may not, or a request asks for a
    rehearsal its caller may not select."""
    REHEARSAL_REVALIDATION_REFUSED = 9102
    """AuthProxy revalidates an earlier selection with ``purpose=revalidate`` and it no longer holds."""
    TENANT_SELECTION_CONFIRMED = 9103
    TENANT_SELECTION_REFUSED = 9104
    TENANT_REVALIDATION_REFUSED = 9105
    NON_DEFAULT_CONTEXT_ACCEPTED = 9106
    """A host reached directly, in Development or through the switching policy, runs a request in a rehearsal."""
    AVAILABILITY_OVERRIDES_USED = 9107
    """A request carries availability overrides the caller may apply."""

    @property
    def event_name(self) -> str:
        """The PascalCase name of the action (``RehearsalSelectionConfirmed``), as logs and events name it."""
        return "".join(part.capitalize() for part in self.name.split("_"))


@dataclass(frozen=True)
class AuditRecord:
    """One audited action.

    Args:
        action: What happened.
        subject: The caller's id, or ``None`` for an anonymous caller.
        tenant: The tenant of the request, when known.
        rehearsal: The rehearsal it concerns, or ``None`` for production.
        detail: What else the action says: the trust that accepted a rehearsal, or the override permission.
        refusal: Why a selection was refused (``not-available``, ``forbidden``, ``switching-not-allowed``,
            ``undeclared``, ``not-proven``), for a refused selection or revalidation.
    """

    action: AuditAction
    subject: str | None
    tenant: str | None
    rehearsal: str | None
    detail: str | None = None
    refusal: str | None = None


@runtime_checkable
class Audit(Protocol):
    """Records audited actions. ``record`` may be sync or async; a failure is logged and never fails the request."""

    def record(self, record: AuditRecord) -> None | Awaitable[None]: ...


def current_span() -> Any:
    """The current recording OpenTelemetry span, or ``None`` when OpenTelemetry is not installed or nothing records."""
    try:
        from opentelemetry import trace
    except ImportError:
        return None
    span = trace.get_current_span()
    return span if span.is_recording() else None


class LoggingAudit:
    """The default audit: a structured log entry in the ``audit`` logger and a ``cratis.audit`` span event."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self.logger = logger or logging.getLogger(AUDIT_LOGGER)

    def record(self, record: AuditRecord) -> None:
        action = record.action.event_name
        self.logger.info(
            MESSAGE,
            action,
            record.subject,
            record.tenant,
            record.rehearsal,
            record.refusal,
            record.detail,
            extra={
                "event_id": int(record.action),
                "audit_action": action,
                "audit_subject": record.subject,
                "audit_tenant": record.tenant,
                "audit_rehearsal": record.rehearsal,
                "audit_detail": record.detail,
                "audit_refusal": record.refusal,
            },
        )
        span = current_span()
        if span is not None:
            attributes = {ACTION_ATTRIBUTE: action}
            if record.tenant:
                attributes[TENANT_ATTRIBUTE] = record.tenant
            if record.rehearsal:
                attributes[REHEARSAL_ATTRIBUTE] = record.rehearsal
            if record.refusal:
                attributes[REFUSAL_ATTRIBUTE] = record.refusal
            span.add_event(SPAN_EVENT, attributes=attributes)


async def record_audit(arc: Arc, record: AuditRecord) -> None:
    """Record ``record`` with the application's audit. A failure is logged and never raised."""
    try:
        result = arc.audit.record(record)
        if inspect.isawaitable(result):
            await result
    except Exception:  # noqa: BLE001
        logging.getLogger(AUDIT_LOGGER).exception("The audited action %s could not be recorded", record.action.name)


def tag_request(tenant: str | None, rehearsal: str | None, elevated: bool) -> None:
    """Tag the current span with the tenant, the rehearsal and whether the request runs in a non-default context."""
    span = current_span()
    if span is None:
        return
    if tenant:
        span.set_attribute(TENANT_ATTRIBUTE, tenant)
    if rehearsal:
        span.set_attribute(REHEARSAL_ATTRIBUTE, rehearsal)
    span.set_attribute(SELECTION_ELEVATED_ATTRIBUTE, elevated)
