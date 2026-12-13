# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Audited actions appended to Chronicle: one event per action, named like it, with the caller as the event source.

The trail belongs to production: an action is appended to the event log of the tenant's production namespace, so it
stays when a rehearsal is merged or reset. The logging default records it too.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cratis_arc import DEFAULT_TENANT
from cratis_arc.auditing import Audit, AuditAction, AuditRecord
from cratis_arc.rehearsals import PRODUCTION
from cratis_chronicle import event_type

if TYPE_CHECKING:
    from .extension import Chronicle

__all__ = [
    "ANONYMOUS_EVENT_SOURCE",
    "AUDIT_EVENT_TYPES",
    "AvailabilityOverridesUsed",
    "ChronicleAudit",
    "NonDefaultContextAccepted",
    "RehearsalRevalidationRefused",
    "RehearsalSelectionConfirmed",
    "RehearsalSelectionRefused",
    "TenantRevalidationRefused",
    "TenantSelectionConfirmed",
    "TenantSelectionRefused",
    "UnknownAuditAction",
    "to_event",
]

ANONYMOUS_EVENT_SOURCE = "anonymous"
"""The event source of an action an anonymous caller caused."""


@event_type
@dataclass
class RehearsalSelectionConfirmed:
    tenant: str
    rehearsal: str
    detail: str


@event_type
@dataclass
class RehearsalSelectionRefused:
    tenant: str
    rehearsal: str
    detail: str
    refusal: str = ""
    """Why: ``not-available``, ``forbidden``, ``switching-not-allowed``, ``undeclared`` or ``not-proven``."""


@event_type
@dataclass
class RehearsalRevalidationRefused:
    tenant: str
    rehearsal: str
    detail: str
    refusal: str = ""
    """Why: ``not-available``, ``forbidden``, ``switching-not-allowed``, ``undeclared`` or ``not-proven``."""


@event_type
@dataclass
class TenantSelectionConfirmed:
    tenant: str
    rehearsal: str
    detail: str


@event_type
@dataclass
class TenantSelectionRefused:
    tenant: str
    rehearsal: str
    detail: str


@event_type
@dataclass
class TenantRevalidationRefused:
    tenant: str
    rehearsal: str
    detail: str


@event_type
@dataclass
class NonDefaultContextAccepted:
    tenant: str
    rehearsal: str
    detail: str


@event_type
@dataclass
class AvailabilityOverridesUsed:
    tenant: str
    rehearsal: str
    detail: str


AUDIT_EVENT_TYPES: dict[AuditAction, type] = {
    AuditAction.REHEARSAL_SELECTION_CONFIRMED: RehearsalSelectionConfirmed,
    AuditAction.REHEARSAL_SELECTION_REFUSED: RehearsalSelectionRefused,
    AuditAction.REHEARSAL_REVALIDATION_REFUSED: RehearsalRevalidationRefused,
    AuditAction.TENANT_SELECTION_CONFIRMED: TenantSelectionConfirmed,
    AuditAction.TENANT_SELECTION_REFUSED: TenantSelectionRefused,
    AuditAction.TENANT_REVALIDATION_REFUSED: TenantRevalidationRefused,
    AuditAction.NON_DEFAULT_CONTEXT_ACCEPTED: NonDefaultContextAccepted,
    AuditAction.AVAILABILITY_OVERRIDES_USED: AvailabilityOverridesUsed,
}
"""The event appended for each audited action. The event type ids are the action names, as in Arc on .NET."""


class UnknownAuditAction(LookupError):
    """An audited action has no event to append."""

    def __init__(self, action: object) -> None:
        super().__init__(f"The audited action '{action}' has no event to append")


def to_event(record: AuditRecord) -> object:
    """The event of an audited action, with an empty string for what the record does not know."""
    event = AUDIT_EVENT_TYPES.get(record.action)
    if event is None:
        raise UnknownAuditAction(record.action)
    values = [record.tenant or "", record.rehearsal or "", record.detail or ""]
    if event in (RehearsalSelectionRefused, RehearsalRevalidationRefused):
        values.append(record.refusal or "")
    return event(*values)


class ChronicleAudit:
    """Records with ``inner`` (the logging default), then appends the action's event to the event log of the
    tenant's production namespace."""

    def __init__(self, inner: Audit, chronicle: Chronicle) -> None:
        self.inner = inner
        self.chronicle = chronicle

    async def record(self, record: AuditRecord) -> None:
        result = self.inner.record(record)
        if inspect.isawaitable(result):
            await result
        if self.chronicle.event_stores is None:
            raise RuntimeError("Chronicle is not started; the audited action was not appended")
        namespace = self.chronicle.namespace_for_tenant(record.tenant or DEFAULT_TENANT)
        store = await self.chronicle._open(namespace, PRODUCTION)
        appended = await store.event_log.append(record.subject or ANONYMOUS_EVENT_SOURCE, to_event(record))
        appended.raise_if_failed()
