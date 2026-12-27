---
title: Chronicle
description: Use Cratis Chronicle with Arc for Python so commands append the events they return, read models Chronicle builds are injected, and tenants map to namespaces.
---

`cratis-arc-chronicle` puts Arc for Python on [Cratis Chronicle](/chronicle/): commands append the events they return to
the event log, read the read models Chronicle builds, and tenants map to Chronicle namespaces. It is built on the
[Chronicle for Python](https://github.com/Cratis/Chronicle.Python) client, `cratis-chronicle`. The [limits](#limits) below
matter before you build on it.

Neither package is on PyPI yet.

## Install

```shell
pip install "cratis-arc @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc"
pip install "cratis-arc-chronicle @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc_chronicle"
```

`cratis-arc-chronicle` depends on `cratis-chronicle` from GitHub, pinned to
[version 1.1.0](https://github.com/Cratis/Chronicle.Python/releases/tag/v1.1.0). The client checks that the kernel is
compatible when it connects, and raises `IncompatibleServerError` when it is not; this version is tested against
Chronicle 19.273.0. The client depends on `cratis-chronicle-contracts`, which it installs from the Chronicle
repository; the gRPC modules of that package are generated from Chronicle's `.proto` files (see
`Source/Clients/Python/README.md` in [Cratis/Chronicle](https://github.com/Cratis/Chronicle)).

## Connect

```python
from cratis_arc import Arc
from cratis_arc_chronicle import Chronicle

arc = Arc("Library", packages=["library"])
arc.use(Chronicle("chronicle://localhost:35000", event_store="library"))
app = arc.asgi()
```

On startup the client connects, and the event types, reactors, reducers, projections and constraints declared in the
application's packages are registered with the event store; reactors and reducers start observing. Each tenant gets
the namespace of its id (the default tenant uses Chronicle's `Default` namespace), created and registered the first
time the tenant uses it. Pass `namespace_for_tenant=` to map tenants differently. On shutdown the client closes.

Run a development kernel with `docker run --rm -p 127.0.0.1:35000:35000 cratis/chronicle:latest-development`.

## Commands append events

```python
@event_type
@dataclass
class BookBorrowed:
    borrower: str


@command
class BorrowBook(BaseModel):
    book_id: BookId = Field(json_schema_extra={"key": True})
    borrower: str

    def handle(self, loans: BookLoans | None) -> Result[BookBorrowed, ValidationResult]:
        if loans is None or loans.on_loan:
            return Result.failure(ValidationResult.error("The book cannot be borrowed", ["book_id"]))
        return Result.success(BookBorrowed(borrower=self.borrower))
```

A handler returns an event, a tuple or a list of events. They are appended to the event log of the tenant's namespace
with the request's correlation id, the caller as identity (in an
[on-behalf session](authorization-and-identity.md#acting-on-behalf-of-a-user) the actor, on behalf of the represented
user), and a `Command` causation naming the command. The event source id is, in order:

1. the field marked `Field(json_schema_extra={"key": True})`, or named by `@command(event_source_id="field")`;
2. a field named `id` typed as a concept;
3. a concept or `UUID` the handler returns beside its events, which is also the command's response.

Return `ForEventSource(other_id, *events, concurrency_scope=...)` to append for another event source. Consecutive
events for one event source are appended atomically in one call; events for different sources are separate appends,
so an earlier group stays appended when a later one is refused. Events are never part of the response, in the
HTTP result or in generated proxies.

### Schedule an event with the events

A command that records a fact and the moment it ends makes two changes that belong together: the event, and the schedule of the
event that ends it. Return both, with `Schedule` for the event to append later, and Arc sends them in one append that Chronicle
commits in one transaction. A refused event never leaves a schedule behind, and a crash never leaves a fact that never ends:

```python
from cratis_arc_chronicle import Schedule


@command
class GrantTrial(BaseModel):
    vessel_id: VesselId = Field(json_schema_extra={"key": True})
    days: int

    def handle(self) -> list[object]:
        ends_at = datetime.now(UTC) + timedelta(days=self.days)
        return [
            TrialGranted(days=self.days),
            # The same key replaces the pending end when a trial is granted again.
            Schedule(f"trial:{self.vessel_id.value}", ends_at, TrialExpired(ends_at=ends_at.isoformat())),
        ]
```

The key names the schedule and is unique in the event sequence. The scheduled event is appended for the command's event source
unless `Schedule(..., event_source_id=...)` names another, and it is frozen when the command runs, so it carries what it needs;
event types with personal or protected data are refused. Everything the append refuses refuses the schedules too, and everything
a schedule refuses refuses the command with a `schedulesRefused` validation result. A key that is being delivered at that moment is
`schedulesDelivering`, which a client may retry. The events of a command that returns schedules must share one event source, and
it must return at least one event: schedule on its own with `event_log.schedule_append`. A scheduled append accepts at most one
concurrency scope. If only one event group specifies a scope and the others specify none, that scope applies to the whole append.
The kernel must be Chronicle 19.245.0 or later. `FakeEventStores` records the schedules in `event_log.schedules`, keyed, without
delivering them.

| Chronicle says | Validation result |
| --- | --- |
| A constraint is violated | reason `constraintViolation`, `reasonDetail` the constraint name, the member when the kernel names the property |
| The concurrency scope no longer holds | reason `concurrencyViolation`, the violation as `state` |
| The append failed otherwise | reason `frameworkFailure` |
| The kernel cannot be reached, or Chronicle is not started | reason `dependencyUnavailable` |

## Read models and the event store

A command handler, a validator, a `validate` method or `provide` can take a read model a reducer or projection builds
(or one declared with Chronicle's `@read_model`): the instance for the command's event source id, read from the
tenant's namespace. Declare it optional (`BookLoans | None`) and reject the command when it is `None`; a required read
model that does not exist fails the command with `dependencyUnavailable`. A command without a key (missing or blank)
fails with `dependencyUnavailable` even when the read model is optional, because nothing could be read. The read model
is injected only into the parameters of the command's own functions (`provide`, validators and `handle`). A query
performed from inside the handler, even with the command's context, work the handler starts, and anything after the
command ends do not get the command's read model.

Commands and queries can also take `cratis_chronicle.EventStore`, `cratis_chronicle.EventSequence` (the event log),
`cratis_chronicle.read_models.ReadModels`, scoped to the tenant's namespace, or `cratis_arc_chronicle.Branches`:

```python
@query
async def history_of(book_id: str, event_log: EventSequence) -> list[BookHistory]:
    return [BookHistory(e.context.event_type.id) for e in await event_log.get_for_event_source_id(book_id)]
```

Observable queries over Chronicle read models are not available: the Chronicle for Python client has no way to watch
a read model yet.

## Rehearsals

Work in a [rehearsal](rehearsals.md#data-in-a-rehearsal) appends to the rehearsal's event store, `{namespace}~{rehearsal}`, never to production's. Arc registers the declared rehearsals with Chronicle with their merge setting, and runs the reactors of a rehearsal's event store in the rehearsal, so they resolve its configuration. `FakeEventStores` keeps a rehearsal's events in the store of its namespace and records the registrations in `registered_rehearsals`.

Ask for `Branches` to start, find and enter [branches](rehearsals.md#branches) of the tenant's event store. In an entered branch, the work's event store, event log and read models are the branch's.

## Event model

The extension contributes its event types (with their ids), reactors (with the events they handle), and the reducers
and projections of each read model (with the events they consume) to the Arc [event model](event-model.md).

## Testing

`cratis_arc_chronicle.testing` runs commands through the real pipeline against in-memory event stores:

```python
from cratis_arc_chronicle.testing import CommandScenario, FakeEventStores

stores = FakeEventStores()
stores.unique("unique-isbn", BookAdded, "isbn")
arc = Arc("Library", packages=["library"]).use(Chronicle(event_stores=stores))

scenario = CommandScenario(arc)
scenario.given_read_model(BookLoans, book_id, BookLoans(title="Dune"))
await scenario.execute(BorrowBook(book_id=book_id, borrower="ada"))
scenario.should_have_appended(BookBorrowed(borrower="ada"), event_source_id=book_id)
```

Appends record their correlation id, causation and identity; unique constraints and concurrency scopes are checked;
`stores.fail_next_append("...")` simulates a kernel error. Reactors, reducers and projections do not run against the
fakes; give the read models a command reads with `given_read_model`, and the events it depends on with `given`.

Tests marked `chronicle` run against a kernel when `CHRONICLE_CONNECTION_STRING` is set.

## Options

| Option | Default | |
| --- | --- | --- |
| `connection_string` | `chronicle://localhost:35000` | A connection string, or the client's `ChronicleConnectionOptions` |
| `event_store` | the application's name | The event store |
| `packages` | the application's packages | Where event types, reactors, reducers, projections and constraints are discovered |
| `namespace_for_tenant` | the tenant id; `Default` for the default tenant | `(tenant) -> namespace` |
| `event_stores` | a client connected on startup | Event stores to use instead, such as `FakeEventStores` in tests |
| `connect_timeout` | `30.0` | Seconds to wait for the kernel on startup |
| `audit` | `True` | Append an event for every [audited action](rehearsals.md#auditing) to the event log of the tenant's production namespace, with the caller as the event source, on top of the application's audit |

The client connects in the application's startup. When you mount Arc into another ASGI application, forward its lifespan; see [Hosting](hosting.md#mount-into-another-application).

## Limits

- Observable queries over Chronicle read models are not available yet: the Python client cannot watch a read model.
  Observe a [MongoDB](mongodb.md) collection that Chronicle projects into instead.
- Events for different event sources in one command are separate appends, not one transaction.
- Reactors, reducers and projections do not run against `FakeEventStores`.
- The Chronicle for Python client is installed from a pinned commit.

See [Limits and gaps](limits-and-gaps.md) for the whole list.

## Related

- [Commands](commands.md) for the pipeline that runs before events are appended.
- [Tenancy](tenancy.md) for how tenants map to namespaces.
- The shared [Chronicle documentation](/chronicle/) for events, projections, reducers and constraints.
