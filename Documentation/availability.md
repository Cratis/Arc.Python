---
title: Availability
description: Gate Arc for Python commands and queries by audience, block, condition and suspension, show the frontend what is unavailable, and write the manifest.
---

Availability decides whether a command or query exists for the caller at all: a feature sold with a package, a module switched off for maintenance, a slice open only for some vessels. It runs before authorization. Authorization asks whether this caller may use something that exists; availability asks whether it exists for them.

Availability is an extension: nothing is gated until you add it.

## Declare the vocabulary

```python
from cratis_arc import Arc
from cratis_arc.availability import Availability, AvailabilityExtension, InMemoryAvailability

definition = (
    Availability()
    .audience("Plus", "Customers on the Plus package")
    .audience("Admin", "Operators")
    .block("Paid", "Sold with Plus", for_=["Plus", "Admin"])
)

memory = InMemoryAvailability()
arc = Arc("Harbor", packages=["harbor"])
arc.use(AvailabilityExtension(definition=definition, audience_source=memory, suspension_source=memory))
```

| Word | Declares |
| --- | --- |
| `audience(name, description)` | A group of callers that can be granted something. A grant for an undeclared audience never matches |
| `block(name, description, for_=, not_=, with_=, when=)` | A reusable gate, used with `with_=name` |
| `scope(namespace, for_=, not_=, with_=, when=)` | A gate on everything in a namespace (`"Harbor.Fleet"`) and below it |
| `value(name, provider, required=False)` | A context value a condition reads as `name.path` |

## Gate a command or query

```python
from __future__ import annotations

from pydantic import BaseModel

from cratis_arc import command, query, read_model
from cratis_arc.availability import Condition, available


@command
@available(for_="Plus", when=Condition.equal("arguments.vesselId", "v-17"))
class DockVessel(BaseModel):
    vessel_id: str

    def handle(self) -> None: ...


@read_model
@available(with_="Paid")
class Berth(BaseModel):
    name: str

    @query
    def all_berths() -> list[Berth]: ...
```

`@available` works above or below `@command`, `@read_model` and `@query`. On a read model it gates all of its queries. Every word on a line must hold:

| Argument | Holds when |
| --- | --- |
| `for_` | the caller holds the audience, or one of the audiences in a list |
| `not_` | the caller holds none of the audiences |
| `with_` | every named block holds |
| `when` | the condition is available |

Several `@available` lines, the scopes above the namespace and the read model's gate all apply together.

## Conditions

`Condition` builds conditions as data, so they can be written to the manifest and evaluated anywhere:

| Builder | |
| --- | --- |
| `is_true(path)` | The value is `true` |
| `equal(path, v)`, `not_equal(path, v)` | Comparison with one value |
| `in_(path, [..])`, `not_in(path, [..])` | Membership |
| `greater_than`, `at_least`, `less_than`, `at_most` | Ordering, for numbers and strings |
| `all(*conditions)`, `any(*conditions)` | Combinations |

A path starts with the value it reads:

| Path | Value |
| --- | --- |
| `tenant` | The tenant id |
| `identity.user` | The principal id |
| `arguments.<name>` | A command property or query argument, by its wire (camelCase) name |
| `<value>.<path>` | A value declared with `Availability.value` |

A value provider receives a dict with `tenant`, `identity` and `arguments`, and may be async. It is read lazily, at most once per request. Return `ABSENT` or `None` when there is no value: any comparison with an absent value is unknown, and only an available outcome opens a gate. Raise when the value cannot be read; the caller gets a retryable `503`, never a denial.

```python
from cratis_arc.availability import ABSENT


def vessel(values: dict) -> dict:
    return vessels.find(values["arguments"].get("vesselId")) or ABSENT


definition = Availability().value("vessel", vessel)


@command
@available(when=Condition.at_least("vessel.length", 10))
class ReserveBerth(BaseModel): ...
```

When data cannot express the rule, use a named condition: a class or object with `evaluate(read)` that returns an `Outcome` (`AVAILABLE`, `UNAVAILABLE` or `UNKNOWN`). `read(path)` is awaitable. The manifest names it by its qualified class name and describes it with its `description` or the first paragraph of its docstring.

```python
from cratis_arc.availability import Outcome


class InHarborHours:
    """Open between six and twenty-two."""

    async def evaluate(self, read) -> Outcome:
        hour = await read("clock.hour")
        return Outcome.AVAILABLE if 6 <= hour < 22 else Outcome.UNAVAILABLE


@command
@available(when=InHarborHours)
class ReserveBerth(BaseModel): ...
```

## Who holds an audience, and what is suspended

An audience source answers which audiences a caller holds; a suspension source answers which paths are switched off. Both are protocols, sync or async, so you can back them with your own storage:

| Protocol | Method |
| --- | --- |
| `AudienceSource` | `grants(subject: AudienceSubject)` returns audience names. The subject has `tenant` and `user`. Return `UNDECIDED` when it cannot decide; raise when the store is down |
| `SuspensionSource` | `suspended()` returns paths; raise when the store is down |

A source with an `add_listener(callback)` method is told about changes, and Arc pushes the new state to the frontend.

Without an audience source, nobody holds any audience; without a suspension source, nothing is suspended.

`InMemoryAvailability` is both, for tests and samples:

```python
memory.grant("Plus", tenant="acme")  # every user of the tenant
memory.grant("Admin", user="u1")  # one user
memory.grant("Preview")  # everyone
memory.withdraw("Plus", tenant="acme")
memory.suspend("Fleet")  # a module, "Fleet/Docking" a slice, or a part's full name
memory.resume("Fleet")
```

Grants from the tenant, the user and the system levels add up; no level takes precedence.

### Paths

A part's path is its namespace after `ArcOptions.segments_to_skip`, joined with `/`: `harbor/fleet/docking.py` is `Fleet/Docking`. A suspended path covers everything below it, by whole segments.

## What the caller gets

| Decision | Status | `authorizationFailureReason` |
| --- | --- | --- |
| A gate does not hold | `403` | `NotAvailable` |
| The part is suspended | `403` | `Suspended` |
| A source or value raised | `503`, `isRetryable: true` | |

The observable query at `/.cratis/availability` tells the frontend what is unavailable to the caller, and pushes a new value when a source changes:

```json
{"unavailable": [{"name": "Harbor.Fleet.Docking.DockVessel", "module": "", "feature": "Fleet", "slice": "Docking", "reason": "Suspended"}]}
```

Everything not listed is available. Pass `part` to ask about one part, and `arguments` (a JSON object) for the arguments its conditions read.

## Development tools

In Development, or when `development_tools=True`:

- `GET /.cratis/availability/model` returns the vocabulary, the gates, the context values and the current overrides.
- `POST /.cratis/availability/overrides` switches parts and audiences for the whole application, to try the application as another customer would see it. The body has `enabledAudiences`, `disabledAudiences`, `enabledPaths` and `disabledPaths`; a disabled path wins over an enabled one.

```bash
curl -X POST localhost:8000/.cratis/availability/overrides \
  -H 'content-type: application/json' -d '{"disabledPaths": ["Fleet/Docking"]}'
```

Elsewhere, both routes answer `404`.

## The availability manifest

`cratis-arc build` writes `availability.json`, a `cratis-availability-manifest` version 1 document with the audiences, blocks, conditions, context values, scopes and parts. It goes to the folder in `[tool.cratis-arc] availability`, or else `ArcOptions.metadata_directory`; with neither, or without the extension, the step does nothing.

```toml
[tool.cratis-arc]
app = "harbor.app:arc"
availability = "metadata"
```

`cratis_arc.availability.manifest.write_manifest(arc, directory)` writes it from code.

## Related

- [Authorization and identity](authorization-and-identity.md): who may use what exists.
- [Proxy generation](proxy-generation.md#build-steps) for `cratis-arc build`.
- [Results](results.md#statuses).
