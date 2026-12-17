# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Appending the events a command returns to Chronicle.

A command handler returns one event, a tuple of events, or a list of events; each is appended to the event log of
the tenant's namespace, for the command's event source::

    @command
    class BorrowBook(BaseModel):
        book_id: BookId = Field(json_schema_extra={"key": True})
        borrower: str

        def handle(self) -> BookBorrowed:
            return BookBorrowed(borrower=self.borrower)

The event source id is, in order: the field marked ``key``, the field named by ``@command(event_source_id=...)``, a
field named ``id`` typed as a concept, or a concept or ``UUID`` the handler returns as the command's response. Wrap
events in :class:`ForEventSource` to append them for another event source.

Return :class:`Schedule` beside the events to have Chronicle append an event when it is due. A command that records a
fact and the moment it ends makes two changes that belong together; Arc sends them in one append that Chronicle commits
in one transaction, so a refused event never leaves a schedule behind and a crash never leaves a fact that never ends::

    def handle(self) -> list[object]:
        return [TrialGranted(days=self.days), Schedule(f"trial:{self.id}", ends_at, TrialExpired(ends_at=...))]

Consecutive events for one event source are appended in one atomic call. Constraint and concurrency refusals become
validation results with reason ``constraintViolation`` (the constraint name in ``reasonDetail``) and
``concurrencyViolation``; any other failure is a ``frameworkFailure``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime
from typing import TYPE_CHECKING, Any

from cratis_arc import CommandResult, Principal, ValidationResult
from cratis_arc.concepts import is_concept
from cratis_arc.naming import camel
from cratis_arc.responses import CommandContext
from cratis_arc.services import UnresolvedDependencyError
from cratis_chronicle import (
    AppendManyResult,
    AppendResult,
    ConcurrencyScope,
    ConcurrencyViolation,
    ConstraintViolation,
    EventSequenceNumber,
    Identity,
    ScheduledAppendsNotSupportedError,
    ScheduledEvent,
    causation,
    correlation,
    identity,
)
from cratis_chronicle.events import is_event_type

if TYPE_CHECKING:
    from cratis_arc.descriptors import CommandDescriptor

    from .extension import Chronicle

__all__ = [
    "COMMAND_CAUSATION",
    "EventsResponseHandler",
    "ForEventSource",
    "Schedule",
    "event_source_id_for",
    "is_appendable",
    "to_validation_results",
]

logger = logging.getLogger("cratis_arc_chronicle")

COMMAND_CAUSATION = "Command"
"""The causation type recorded on events a command appended, as Arc on .NET records it."""

_PROPERTY_NAME_DETAIL = "PropertyName"


class ForEventSource:
    """Events a command handler returns for an event source other than the command's own.

    >>> ForEventSource(shelf_id, BookShelved(title="Dune"))  # doctest: +SKIP

    ``concurrency_scope`` makes the append fail with a ``concurrencyViolation`` when the event source changed after the
    sequence number the handler read.
    """

    __slots__ = ("concurrency_scope", "event_source_id", "events")

    def __init__(
        self, event_source_id: Any, *events: object, concurrency_scope: ConcurrencyScope | None = None
    ) -> None:
        if not events:
            raise ValueError("ForEventSource needs at least one event")
        unknown = [type(e).__qualname__ for e in events if not is_event_type(type(e))]
        if unknown:
            raise TypeError(f"Not event types: {', '.join(unknown)}. Decorate them with @event_type")
        self.event_source_id = event_source_id
        self.events = tuple(events)
        self.concurrency_scope = concurrency_scope

    def __repr__(self) -> str:
        return f"ForEventSource({self.event_source_id!r}, {', '.join(map(repr, self.events))})"


class Schedule:
    """An event a command handler returns for Chronicle to append when it is due, beside the events to append now.

    >>> Schedule("trial:vessel-1", ends_at, TrialExpired(ends_at=ends_at.isoformat()))  # doctest: +SKIP

    ``key`` names the schedule and is unique in the event sequence: a pending schedule of the same key is replaced, so
    granting again replaces the pending end. The event is frozen when the command runs, so it carries what it needs, and
    event types with personal or protected data are refused. It is scheduled for the command's event source unless
    ``event_source_id`` names another.
    """

    __slots__ = ("due", "event", "event_source_id", "key")

    def __init__(self, key: str, due: datetime, event: object, *, event_source_id: Any = None) -> None:
        if not key or not key.strip():
            raise ValueError("A schedule needs a key")
        if not is_event_type(type(event)):
            raise TypeError(f"Not an event type: {type(event).__qualname__}. Decorate it with @event_type")
        self.key = key
        self.due = due
        self.event = event
        self.event_source_id = event_source_id

    def __repr__(self) -> str:
        return f"Schedule({self.key!r}, {self.due!r}, {self.event!r})"


def is_appendable(annotation: Any) -> bool:
    """Whether instances of ``annotation`` are appended rather than returned as the response."""
    return isinstance(annotation, type) and (
        is_event_type(annotation) or issubclass(annotation, (ForEventSource, Schedule))
    )


def _key_text(value: Any) -> str | None:
    if value is None:
        return None
    if is_concept(type(value)):
        return _key_text(value.value)
    text = str(value)
    return text or None


def event_source_id_for(command: Any, descriptor: CommandDescriptor, response: Any = None) -> str | None:
    """The event source id the events of ``command`` are appended for, or ``None`` when it has none.

    The field marked ``key`` (or named by ``@command(event_source_id=...)``), then a concept-typed ``id`` field, then a
    concept or ``UUID`` the handler returned as the response.
    """
    key = descriptor.key_field
    if key is not None:
        return _key_text(getattr(command, key.name, None))
    for field in descriptor.fields:
        if field.name == "id" and is_concept(field.annotation):
            return _key_text(getattr(command, "id", None))
    if response is not None and (is_concept(type(response)) or isinstance(response, uuid.UUID)):
        return _key_text(response)
    return None


def _identity_of(principal: Principal) -> Identity | None:
    """Who caused the events: the caller, or in an on-behalf session the actor on behalf of the caller, as Arc on
    .NET records it."""
    if not principal.is_authenticated:
        return None
    name = principal.name or principal.id
    caller = Identity(subject=principal.id, name=name, user_name=name)
    actor = principal.actor
    if actor is None:
        return caller
    actor_name = actor.name or actor.id
    return Identity(subject=actor.id, name=actor_name, user_name=actor_name, on_behalf_of=caller)


def _describe(sequence_number: int) -> str:
    if sequence_number == EventSequenceNumber.UNAVAILABLE:
        return "no events"
    if sequence_number <= EventSequenceNumber.MAX:
        return f"events up to sequence number {sequence_number}"
    return "an unknown position"


def _constraint_result(violation: ConstraintViolation) -> ValidationResult:
    member = violation.details.get(_PROPERTY_NAME_DETAIL)
    return ValidationResult.error(
        violation.message or f"The constraint '{violation.constraint_name}' was violated",
        [camel(member)] if member else [],
        reason="constraintViolation",
        reason_detail=violation.constraint_name,
    )


def _concurrency_result(violation: ConcurrencyViolation) -> ValidationResult:
    return ValidationResult.error(
        f"Event source '{violation.event_source_id}' has new events since the command read it: expected "
        f"{_describe(violation.expected_sequence_number)}, but it has {_describe(violation.actual_sequence_number)}. "
        "Read it again and resubmit.",
        state={camel(k): v for k, v in asdict(violation).items()},
        reason="concurrencyViolation",
    )


def to_validation_results(result: AppendResult | AppendManyResult) -> list[ValidationResult]:
    """The validation results that describe why Chronicle refused an append."""
    results = [_constraint_result(v) for v in result.constraint_violations]
    results += [_concurrency_result(v) for v in result.concurrency_violations]
    results += [ValidationResult.error(e, reason="frameworkFailure") for e in result.errors]
    return results or [ValidationResult.error("Chronicle refused the append", reason="frameworkFailure")]


def _failure(message: str) -> CommandResult:
    return CommandResult(validation_results=[ValidationResult.error(message, reason="frameworkFailure")])


Group = tuple[str, list[object], ConcurrencyScope | None]


def _schedule_failure(errors: Sequence[str]) -> CommandResult | None:
    """The refusal of the schedules of an append, or ``None`` when Chronicle did not refuse them."""
    if "SchedulesDelivering" in errors:
        return CommandResult(
            validation_results=[
                ValidationResult.error(
                    "A schedule of this command is being delivered right now. Try again in a moment.",
                    reason="schedulesDelivering",
                )
            ]
        )
    if "SchedulesRefused" in errors:
        reasons = " ".join(e for e in errors if e != "SchedulesRefused")
        return CommandResult(
            validation_results=[
                ValidationResult.error(f"A schedule of this command was refused: {reasons}", reason="schedulesRefused")
            ]
        )
    return None


def _groups(values: Sequence[Any], default_source: Callable[[], str | None]) -> list[Group] | None:
    """Consecutive events for one event source, in order; ``None`` when an event has no event source."""
    groups: list[Group] = []
    for value in values:
        if isinstance(value, ForEventSource):
            source, events, scope = _key_text(value.event_source_id), list(value.events), value.concurrency_scope
        else:
            source, events, scope = default_source(), [value], None
        if source is None:
            return None
        if groups and groups[-1][0] == source and groups[-1][2] is None and scope is None:
            groups[-1][1].extend(events)
        else:
            groups.append((source, events, scope))
    return groups


def _scheduled_append_refusal(
    command_name: str, sources: set[str], concurrency_scopes: set[ConcurrencyScope]
) -> CommandResult | None:
    if len(sources) != 1:
        return _failure(
            f"'{command_name}' returned events for more than one event source with a schedule. "
            "The events and the schedules of one append commit together, so they share one event source."
        )
    if len(concurrency_scopes) > 1:
        return _failure(
            f"'{command_name}' returned events with distinct concurrency scopes alongside a schedule. "
            "An atomic append with schedules accepts only one concurrency scope."
        )
    return None


class EventsResponseHandler:
    """The response value handler that appends returned events to the event log of the tenant's namespace."""

    def __init__(self, chronicle: Chronicle) -> None:
        self._chronicle = chronicle

    def can_handle(self, context: CommandContext, value: Any) -> bool:
        return is_appendable(type(value))

    async def handle(self, context: CommandContext, values: list[Any]) -> CommandResult | None:
        command, descriptor = context.command, context.descriptor
        schedules = [value for value in values if isinstance(value, Schedule)]
        values = [value for value in values if not isinstance(value, Schedule)]
        default_source = lambda: event_source_id_for(command, descriptor, context.response)  # noqa: E731
        if schedules:
            return await self._handle_with_schedules(context, values, schedules, default_source)
        groups = _groups(values, default_source)
        if groups is None:
            return _failure(
                f"'{descriptor.name}' returned an event, but declares no key field and gave no event source id. "
                "Mark a field with Field(json_schema_extra={'key': True}) or return ForEventSource(id, event)."
            )
        # What the command appended, unwrapped, is what CommandResult.events and the testing helpers report.
        context.values[:] = [event for value in context.values for event in _unwrapped(value)]
        try:
            store = await self._chronicle.event_store_for(context.context)
            event_log = store.event_log
            with ExitStack() as scope:
                scope.enter_context(correlation(context.context.correlation_id))
                scope.enter_context(
                    causation(
                        COMMAND_CAUSATION,
                        {"commandType": descriptor.name, "commandTypeFullName": descriptor.full_name},
                    )
                )
                caller = _identity_of(context.context.principal)
                if caller is not None:
                    scope.enter_context(identity(caller))
                for source, events, concurrency_scope in groups:
                    result: AppendResult | AppendManyResult
                    if len(events) == 1:
                        result = await event_log.append(source, events[0], concurrency_scope=concurrency_scope)
                    else:
                        result = await event_log.append_many(source, events, concurrency_scope=concurrency_scope)
                    if not result.is_success:
                        return CommandResult(validation_results=to_validation_results(result))
        except UnresolvedDependencyError as error:
            logger.warning("Chronicle is unavailable: %s", error)
            return CommandResult(
                validation_results=[
                    ValidationResult.error("Chronicle is not available", reason="dependencyUnavailable")
                ]
            )
        except Exception as error:  # noqa: BLE001 - reported to the caller as a framework failure
            logger.exception("Arc could not append events to Chronicle", exc_info=error)
            return _failure("The events could not be recorded")
        return None

    async def _handle_with_schedules(
        self,
        context: CommandContext,
        values: list[Any],
        schedules: list[Schedule],
        default_source: Callable[[], str | None],
    ) -> CommandResult | None:
        """Append the events and the schedules in one atomic call, or nothing."""
        descriptor = context.descriptor
        groups = _groups(values, default_source)
        if not groups:
            return _failure(
                f"'{descriptor.name}' returned a schedule without an event to append with it. "
                "Return the event beside the schedule, or schedule on its own with the event log."
            )
        sources = {source for source, _, _ in groups}
        concurrency_scopes = {scope for _, _, scope in groups if scope is not None}
        if (refusal := _scheduled_append_refusal(descriptor.name, sources, concurrency_scopes)) is not None:
            return refusal
        concurrency_scope = next(iter(concurrency_scopes), None)
        source = groups[0][0]
        events = [event for _, group_events, _ in groups for event in group_events]
        scheduled: list[ScheduledEvent] = []
        for schedule in schedules:
            target = _key_text(schedule.event_source_id) if schedule.event_source_id is not None else source
            scheduled.append(ScheduledEvent(schedule.key, schedule.due, str(target), schedule.event))
        context.values[:] = [event for value in context.values for event in _unwrapped(value)]
        try:
            store = await self._chronicle.event_store_for(context.context)
            with ExitStack() as scope:
                scope.enter_context(correlation(context.context.correlation_id))
                scope.enter_context(
                    causation(
                        COMMAND_CAUSATION,
                        {"commandType": descriptor.name, "commandTypeFullName": descriptor.full_name},
                    )
                )
                caller = _identity_of(context.context.principal)
                if caller is not None:
                    scope.enter_context(identity(caller))
                result = await store.event_log.append_many_with_schedules(
                    source, events, scheduled, concurrency_scope=concurrency_scope
                )
            if not result.is_success:
                return _schedule_failure(result.errors) or CommandResult(
                    validation_results=to_validation_results(result)
                )
        except ScheduledAppendsNotSupportedError as error:
            logger.warning("The Chronicle kernel cannot commit schedules with an append: %s", error)
            return _failure("The Chronicle kernel cannot commit schedules with events; it needs 19.245.0 or later")
        except UnresolvedDependencyError as error:
            logger.warning("Chronicle is unavailable: %s", error)
            return CommandResult(
                validation_results=[
                    ValidationResult.error("Chronicle is not available", reason="dependencyUnavailable")
                ]
            )
        except Exception as error:  # noqa: BLE001 - reported to the caller as a framework failure
            logger.exception("Arc could not append events to Chronicle", exc_info=error)
            return _failure("The events could not be recorded")
        return None


def _unwrapped(value: Any) -> tuple[object, ...]:
    if isinstance(value, Schedule):
        return ()
    return value.events if isinstance(value, ForEventSource) else (value,)
