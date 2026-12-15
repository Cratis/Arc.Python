# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Testing commands that append events, in process and without a kernel.

:class:`FakeEventStores` stands in for Chronicle: appends are recorded with the correlation id, causation and
identity they were made under, unique constraints and concurrency scopes are checked, and read model instances are
whatever the test gives. :class:`CommandScenario` runs commands through the real Arc pipeline against it::

    arc = Arc("Library", packages=["library"]).use(Chronicle(event_stores=FakeEventStores()))
    scenario = CommandScenario(arc)
    scenario.given(book_id, BookAdded(title="Dune"))
    result = await scenario.execute(BorrowBook(book_id=book_id, borrower="ada"))
    scenario.should_have_appended(BookBorrowed(borrower="ada"), event_source_id=book_id)

Reactors, reducers and projections do not run; give the read models a command reads with
:meth:`CommandScenario.given_read_model`. A rehearsal's event store is the fake store of its namespace,
``{namespace}~{rehearsal}``, and its events carry the rehearsal in their context. A branch started through the fake
branches is a :class:`FakeBranch`; its event store is the fake store of ``{namespace}~{main or rehearsal}~{branch}``,
and its events carry the branch.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from cratis_arc import Arc, CommandResult, Principal
from cratis_arc.rehearsals.overlays import branch_suffix_for
from cratis_arc.testing import Scenario
from cratis_chronicle import (
    DEFAULT_NAMESPACE,
    AppendedEvent,
    AppendManyResult,
    AppendResult,
    ConcurrencyScope,
    ConcurrencyViolation,
    ConstraintViolation,
    EventContext,
    EventSequenceNumber,
    ScheduledEvent,
    ScheduleResult,
    ScheduleStatus,
)
from cratis_chronicle.branches import (
    MAIN_ORIGIN,
    NAMESPACE_SEPARATOR,
    BranchLease,
    BranchNotFoundError,
    BranchReference,
    BranchStatus,
    ensure_valid_rehearsal_name,
)
from cratis_chronicle.correlation import current_causation, current_correlation_id, current_identity
from cratis_chronicle.events import event_type_of, is_event_type
from cratis_chronicle.read_models import read_model_descriptor_of

from .extension import Chronicle

__all__ = [
    "CommandScenario",
    "FakeBranch",
    "FakeBranches",
    "FakeEventLog",
    "FakeEventStore",
    "FakeEventStores",
    "FakeReadModels",
    "UniqueConstraint",
]


@dataclass(frozen=True)
class UniqueConstraint:
    """A value of ``property`` of ``event_type`` may be held by one event source at a time, per namespace."""

    name: str
    event_type: type
    property: str
    message: str = ""
    ignore_casing: bool = False

    def value_of(self, event: object) -> Any:
        value = getattr(event, self.property, None)
        value = getattr(value, "value", value)
        return value.lower() if self.ignore_casing and isinstance(value, str) else value


class FakeEventLog:
    """An in-memory event log with the append surface of :class:`cratis_chronicle.EventSequence`."""

    def __init__(self, store: FakeEventStore) -> None:
        self._store = store
        self.events: list[AppendedEvent] = []
        self.schedules: dict[str, ScheduledEvent] = {}
        """The pending schedules by key: what a command asked Chronicle to append when it is due."""

    def _violations(self, source: str, events: Sequence[object]) -> list[ConstraintViolation]:
        violations = []
        for constraint in self._store.constraints:
            for event in events:
                if type(event) is not constraint.event_type:
                    continue
                value = constraint.value_of(event)
                for existing in self.events:
                    if (
                        type(existing.content) is constraint.event_type
                        and existing.context.event_source_id != source
                        and constraint.value_of(existing.content) == value
                    ):
                        violations.append(
                            ConstraintViolation(
                                event_type_id=event_type_of(event).id,
                                sequence_number=existing.context.sequence_number,
                                constraint_name=constraint.name,
                                message=constraint.message or f"'{value}' is already in use",
                                details={"PropertyName": constraint.property},
                            )
                        )
        return violations

    def _tail(self, source: str, event_types: Sequence[type]) -> int:
        matching = [
            e.context.sequence_number
            for e in self.events
            if e.context.event_source_id == source and (not event_types or type(e.content) in event_types)
        ]
        return matching[-1] if matching else EventSequenceNumber.UNAVAILABLE

    def _concurrency(self, source: str, scope: ConcurrencyScope | None) -> list[ConcurrencyViolation]:
        if scope is None:
            return []
        actual = self._tail(source, scope.event_types)
        if scope.expects_no_matching_event:
            failed = actual != EventSequenceNumber.UNAVAILABLE
        elif scope.sequence_number == EventSequenceNumber.UNAVAILABLE:
            failed = False
        else:
            failed = actual != EventSequenceNumber.UNAVAILABLE and actual > scope.sequence_number
        return [ConcurrencyViolation(source, scope.sequence_number, actual)] if failed else []

    def _record(self, source: str, events: Sequence[object]) -> tuple[uuid.UUID, list[int]]:
        correlation_id = current_correlation_id()
        numbers = []
        for event in events:
            context = EventContext(
                event_type=event_type_of(event),
                event_source_id=source,
                sequence_number=len(self.events),
                occurred=datetime.now(UTC),
                event_store=self._store.name,
                namespace=self._store.namespace,
                correlation_id=correlation_id,
                causation=current_causation(),
                caused_by=current_identity(),
                subject=source,
                rehearsal=self._store.rehearsal,
                branch=self._store.branch_reference,
            )
            self.events.append(AppendedEvent(context, event))
            self._store.stores.appended.append(self.events[-1])
            numbers.append(context.sequence_number)
        return correlation_id, numbers

    async def append(
        self, event_source_id: Any, event: object, *, concurrency_scope: ConcurrencyScope | None = None, **_: Any
    ) -> AppendResult:
        """Append one event, unless a unique constraint or the concurrency scope refuses it."""
        result = await self.append_many(event_source_id, [event], concurrency_scope=concurrency_scope)
        number = result.sequence_numbers[0] if result.sequence_numbers else EventSequenceNumber.UNAVAILABLE
        return AppendResult(
            result.correlation_id,
            number,
            result.constraint_violations,
            result.concurrency_violations,
            result.errors,
        )

    async def append_many(
        self,
        event_source_id: Any,
        events: Sequence[object],
        *,
        concurrency_scope: ConcurrencyScope | None = None,
        **_: Any,
    ) -> AppendManyResult:
        """Append events for one event source atomically: all of them, or none when one is refused."""
        source = str(event_source_id)
        self._store.stores.calls.append((source, list(events)))
        constraints = self._violations(source, events)
        concurrency = self._concurrency(source, concurrency_scope)
        errors = self._store.stores.take_errors()
        if constraints or concurrency or errors:
            return AppendManyResult(current_correlation_id(), (), tuple(constraints), tuple(concurrency), errors)
        correlation_id, numbers = self._record(source, events)
        return AppendManyResult(correlation_id, tuple(numbers))

    async def append_many_with_schedules(
        self,
        event_source_id: Any,
        events: Sequence[object],
        schedules: Sequence[ScheduledEvent],
        *,
        concurrency_scope: ConcurrencyScope | None = None,
        **_: Any,
    ) -> AppendManyResult:
        """Append events and record schedules together: all of it, or none when anything is refused.

        The schedules are recorded in :attr:`schedules`, keyed, and a key recorded again replaces the earlier one. They
        are not delivered, because the fake has no clock. A blank key, or a key twice, refuses the whole append.
        """
        keys = [schedule.key for schedule in schedules]
        refused = [
            "SchedulesRefused",
            *(
                f"Scheduled append '{schedule.key}': the key is empty"
                for schedule in schedules
                if not schedule.key.strip()
            ),
        ]
        if not events or any(not schedule.key.strip() for schedule in schedules) or len(set(keys)) != len(keys):
            return AppendManyResult(current_correlation_id(), (), (), (), tuple(refused))
        result = await self.append_many(event_source_id, events, concurrency_scope=concurrency_scope)
        if not result.is_success:
            return result
        for schedule in schedules:
            self.schedules[schedule.key] = schedule
        return AppendManyResult(
            result.correlation_id,
            result.sequence_numbers,
            schedules=tuple(ScheduleResult(ScheduleStatus.SCHEDULED, 1) for _ in schedules),
        )

    async def get_for_event_source_id(self, event_source_id: Any, **_: Any) -> list[AppendedEvent]:
        """The events of an event source, in order."""
        return [e for e in self.events if e.context.event_source_id == str(event_source_id)]


class FakeReadModels:
    """Read model instances a test gives, read back by key like :class:`cratis_chronicle.read_models.ReadModels`."""

    def __init__(self) -> None:
        self.instances: dict[tuple[str, str], Any] = {}

    def set(self, read_model: type, key: Any, instance: Any) -> None:
        self.instances[(read_model_descriptor_of(read_model).id, str(getattr(key, "value", key)))] = instance

    async def get_instance_by_key(self, read_model: type, key: str, **_: Any) -> Any:
        return self.instances.get((read_model_descriptor_of(read_model).id, str(key)))


@dataclass
class FakeBranch:
    """A branch started through :class:`FakeBranches`, with the attributes of :class:`cratis_chronicle.Branch`."""

    stores: FakeEventStores
    name: str
    id: str
    origin: str
    fork_point: int
    namespace: str
    lease: BranchLease
    tags: tuple[str, ...] = ()
    status: BranchStatus = BranchStatus.ACTIVE
    merged: list[int] | None = None
    """The sequence numbers of the events merged, every event when empty, once merged."""

    @property
    def reference(self) -> BranchReference:
        return BranchReference(self.name, self.id)

    async def renew(self) -> FakeBranch:
        self.status = BranchStatus.ACTIVE
        return self

    async def discard(self) -> FakeBranch:
        self.status = BranchStatus.DISCARDED
        return self

    async def merge(self, events: Iterable[int] | None = None) -> FakeBranch:
        self.merged = list(events or ())
        self.status = BranchStatus.MERGED
        return self

    async def get_event_store(self) -> FakeEventStore:
        store = self.stores.store(self.namespace)
        store.branch = self.name
        return store


class FakeBranches:
    """The rehearsals and branches of a namespace, like :class:`cratis_chronicle.branches.Branches` with the kernel:
    rehearsals registered, branches started, found and merged."""

    def __init__(self, store: FakeEventStore) -> None:
        self._store = store

    async def register_rehearsal(self, rehearsal: str, *, allow_merge: bool = False) -> None:
        self._store.stores.registered_rehearsals.append((self._store.namespace, rehearsal, allow_merge))

    async def for_rehearsal(self, rehearsal: str) -> FakeEventStore:
        return self._store.stores.store(f"{self._store.namespace}{NAMESPACE_SEPARATOR}{rehearsal.lower()}")

    async def merge_rehearsal(self, rehearsal: str, events: Iterable[int] | None = None) -> None:
        self._store.stores.merged_rehearsals.append((self._store.namespace, rehearsal, list(events or ())))

    async def start(
        self,
        name: str,
        branch_id: str,
        lease: BranchLease,
        *,
        rehearsal: str | None = None,
        tags: Iterable[str] = (),
    ) -> FakeBranch:
        lease.ensure_valid()
        origin = MAIN_ORIGIN if rehearsal is None else ensure_valid_rehearsal_name(rehearsal)
        segment = "main" if rehearsal is None else rehearsal.lower()
        origin_namespace = self._store.namespace if rehearsal is None else f"{self._store.namespace}~{segment}"
        events = self._store.stores.store(origin_namespace).event_log.events
        branch = FakeBranch(
            stores=self._store.stores,
            name=name,
            id=branch_id,
            origin=origin,
            fork_point=events[-1].context.sequence_number if events else EventSequenceNumber.UNAVAILABLE,
            namespace=NAMESPACE_SEPARATOR.join((self._store.namespace, segment, branch_suffix_for(branch_id))),
            lease=lease,
            tags=tuple(tags),
        )
        self._store.stores.branches[(self._store.namespace, name, branch_id)] = branch
        return branch

    async def get(self, name: str, branch_id: str) -> FakeBranch | None:
        return self._store.stores.branches.get((self._store.namespace, name, branch_id))

    async def get_open(self, name: str) -> list[FakeBranch]:
        open_statuses = (BranchStatus.ACTIVE, BranchStatus.EXPIRING, BranchStatus.EXPIRED)
        return [
            b
            for (namespace, branch_name, _), b in self._store.stores.branches.items()
            if namespace == self._store.namespace and branch_name == name and b.status in open_statuses
        ]

    async def _get_required(self, name: str, branch_id: str) -> FakeBranch:
        branch = await self.get(name, branch_id)
        if branch is None:
            raise BranchNotFoundError(name, branch_id)
        return branch


class FakeEventStore:
    """One namespace of :class:`FakeEventStores`; a rehearsal's is ``{namespace}~{rehearsal}``."""

    def __init__(self, stores: FakeEventStores, name: str, namespace: str) -> None:
        self.stores = stores
        self.name = name
        self.namespace = namespace
        self.event_log = FakeEventLog(self)
        self.read_models = FakeReadModels()
        self.branches = FakeBranches(self)
        self.branch: str | None = None
        """The name of the branch this is the event store of, if it is a branch's."""

    @property
    def branch_reference(self) -> BranchReference | None:
        """The branch the events appended here belong to, if any."""
        if self.branch is None:
            return None
        found = (b for b in self.stores.branches.values() if b.namespace == self.namespace)
        branch = next(found, None)
        return branch.reference if branch is not None else None

    @property
    def rehearsal(self) -> str | None:
        """The rehearsal of the namespace, by the name it was registered with, or ``None`` for production and a
        branch of production."""
        parts = self.namespace.split(NAMESPACE_SEPARATOR)
        if len(parts) < 2 or (len(parts) == 3 and parts[1] == "main"):
            return None
        production, physical = parts[0], parts[1]
        registered = (r for n, r, _ in self.stores.registered_rehearsals if n == production and r.lower() == physical)
        return next(registered, physical)

    @property
    def constraints(self) -> list[UniqueConstraint]:
        return self.stores.constraints


@dataclass
class FakeEventStores:
    """In-memory event stores, one per namespace. Pass to :class:`~cratis_arc_chronicle.Chronicle` as ``event_stores``.

    Args:
        name: The event store name the fake stores report.
        constraints: Unique constraints checked on every append.
    """

    name: str = "test"
    constraints: list[UniqueConstraint] = field(default_factory=list)
    namespaces: dict[str, FakeEventStore] = field(default_factory=dict)
    appended: list[AppendedEvent] = field(default_factory=list)
    """Every event appended, in every namespace, in order."""
    calls: list[tuple[str, list[object]]] = field(default_factory=list)
    """Every append call: the event source id and the events, accepted or not."""
    registered_rehearsals: list[tuple[str, str, bool]] = field(default_factory=list)
    """Every rehearsal registered: the production namespace, the rehearsal and whether merging is allowed."""
    merged_rehearsals: list[tuple[str, str, list[int]]] = field(default_factory=list)
    """Every rehearsal merged: the production namespace, the rehearsal and the events merged (all when empty)."""
    branches: dict[tuple[str, str, str], FakeBranch] = field(default_factory=dict)
    """Every branch started, by its production namespace, name and id."""
    _errors: list[str] = field(default_factory=list, init=False, repr=False)

    def store(self, namespace: str = DEFAULT_NAMESPACE) -> FakeEventStore:
        """The fake event store of ``namespace``."""
        if namespace not in self.namespaces:
            self.namespaces[namespace] = FakeEventStore(self, self.name, namespace)
        return self.namespaces[namespace]

    async def get(self, namespace: str) -> FakeEventStore:
        return self.store(namespace)

    async def close(self) -> None:
        return None

    def unique(
        self, name: str, event_type: type, property: str, *, message: str = "", ignore_casing: bool = False
    ) -> None:
        """Refuse an event whose ``property`` value another event source already holds."""
        self.constraints.append(UniqueConstraint(name, event_type, property, message, ignore_casing))

    def fail_next_append(self, *errors: str) -> None:
        """Make the next append fail with ``errors``, as the kernel reports an error."""
        self._errors.extend(errors or ("The append failed",))

    def take_errors(self) -> tuple[str, ...]:
        """The errors :meth:`fail_next_append` queued, which the next append reports."""
        errors, self._errors[:] = tuple(self._errors), []
        return errors


EventMatch = object | type | Callable[[Any], bool]


def _matches(expected: EventMatch, event: AppendedEvent) -> bool:
    if isinstance(expected, type):
        return isinstance(event.content, expected)
    if callable(expected) and not is_event_type(type(expected)):
        return bool(expected(event.content))
    return bool(event.content == expected)


class CommandScenario:
    """Runs commands of an application that uses :class:`~cratis_arc_chronicle.Chronicle` against fake event stores.

    The application's Chronicle extension is pointed at ``event_stores`` (new :class:`FakeEventStores` by default),
    so no kernel is needed. Each :meth:`execute` records what that command appended.
    """

    def __init__(
        self,
        arc: Arc,
        *,
        principal: Principal | None = None,
        tenant_id: str | None = None,
        event_stores: FakeEventStores | None = None,
    ) -> None:
        chronicle = arc.features.get("chronicle")
        if not isinstance(chronicle, Chronicle):
            raise ValueError("The application does not use the Chronicle extension: arc.use(Chronicle(...))")
        if event_stores is None:
            existing = chronicle.event_stores
            event_stores = existing if isinstance(existing, FakeEventStores) else FakeEventStores()
        chronicle.event_stores = event_stores  # type: ignore[assignment]
        self.chronicle = chronicle
        self.event_stores = event_stores
        self.scenario = Scenario(arc, principal=principal, tenant_id=tenant_id)
        self.result: CommandResult | None = None
        self.appended: list[AppendedEvent] = []
        """What the last command appended."""

    @property
    def store(self) -> FakeEventStore:
        """The fake event store of the scenario's tenant."""
        return self.event_stores.store(self.chronicle.namespace_of(self.scenario.context()))

    def given(self, event_source_id: Any, *events: object) -> CommandScenario:
        """Events that already happened, appended for ``event_source_id`` without running a command."""
        source = str(getattr(event_source_id, "value", event_source_id))
        self.store.event_log._record(source, events)
        return self

    def given_read_model(self, read_model: type, key: Any, instance: Any) -> CommandScenario:
        """The read model instance a command reads for ``key``."""
        self.store.read_models.set(read_model, key, instance)
        return self

    async def execute(self, command: Any) -> CommandResult:
        """Execute ``command`` through the whole pipeline; :attr:`appended` holds what it appended."""
        before = len(self.event_stores.appended)
        self.result = await self.scenario.execute(command)
        self.appended = self.event_stores.appended[before:]
        return self.result

    @property
    def appended_events(self) -> list[object]:
        """The content of the events the last command appended."""
        return [e.content for e in self.appended]

    def should_have_appended(self, expected: EventMatch, *, event_source_id: Any = None) -> AppendedEvent:
        """Assert the last command appended an event equal to ``expected`` (an event, an event type or a predicate)."""
        source = None if event_source_id is None else str(getattr(event_source_id, "value", event_source_id))
        for event in self.appended:
            if _matches(expected, event) and (source is None or event.context.event_source_id == source):
                return event
        raise AssertionError(f"Expected {expected!r} to be appended; appended {self.appended_events!r}")

    def should_not_have_appended(self, expected: EventMatch | None = None) -> None:
        """Assert the last command appended no event matching ``expected``, or no event at all."""
        found = [e for e in self.appended if expected is None or _matches(expected, e)]
        if found:
            raise AssertionError(f"Expected nothing like {expected!r} to be appended; appended {found!r}")

    def should_have_constraint_violation(self, constraint: str | None = None) -> None:
        """Assert the last command was refused by a constraint, optionally the one named ``constraint``."""
        self._should_have_reason("constraintViolation", constraint)

    def should_have_concurrency_violation(self) -> None:
        """Assert the last command was refused because its event source changed since it was read."""
        self._should_have_reason("concurrencyViolation", None)

    def _should_have_reason(self, reason: str, detail: str | None) -> None:
        results = self.result.validation_results if self.result is not None else []
        if not any(r.reason == reason and (detail is None or r.reason_detail == detail) for r in results):
            raise AssertionError(f"Expected a '{reason}' result{f' for {detail!r}' if detail else ''}; got {results!r}")
