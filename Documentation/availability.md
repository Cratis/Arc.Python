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
| `AudienceSource` | `grants(subject: AudienceSubject)` returns audience names. The subject has `tenant`, `user` and `rehearsal` (`None` in production). Return `UNDECIDED` when it cannot decide; raise when the store is down |
| `SuspensionSource` | `suspended()` returns paths; raise when the store is down. An optional `suspended_in(rehearsal)` returns the paths suspended only in that rehearsal |

A source with an `add_listener(callback)` method is told about changes, and Arc pushes the new state to the frontend.

Without an audience source, nobody holds any audience; without a suspension source, nothing is suspended.

`InMemoryAvailability` is both, for tests and samples:

```python
memory.grant("Plus", tenant="acme")  # every user of the tenant
memory.grant("Admin", user="u1")  # one user
memory.grant("Preview")  # everyone
memory.withdraw("Plus", tenant="acme")
memory.grant("Beta", rehearsal="Staging")  # everyone, while a request runs in the rehearsal
memory.suspend("Fleet")  # a module, "Fleet/Docking" a slice, or a part's full name
memory.resume("Fleet")
memory.suspend("Fleet/Billing", rehearsal="Staging")  # only in the rehearsal
```

Grants from the tenant, the user, the system and the rehearsal levels add up; no level takes precedence.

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

## Rehearsal presets and availability overrides

What a request sees is layered, and each layer is applied on top of the one before:

1. The gates and the grants the caller really holds.
2. The preset of the [rehearsal](rehearsals.md) the request runs in: the audiences it grants and the parts it suspends.
3. The availability overrides the caller sends with the request.

Suspensions are never overridable. A part suspended by a source or by the rehearsal preset stays suspended whatever the overrides say. A preset grants only declared audiences.

Overrides belong to one caller and travel with every request in the `x-cratis-availability-overrides` header. Arc never keeps them, and they never change what anyone else sees. How far they may change anything is the caller's override permission:

| Permission | Effect |
| --- | --- |
| `none` | Overrides are dropped |
| `narrow` | Audiences and parts can be switched off, never on |
| `widen` | Audiences and parts can be switched on and off |

In Development a caller may widen. Elsewhere overrides are only possible inside a rehearsal that [declares them](rehearsals.md#availability-overrides-inside-a-rehearsal), for the callers it lets use them; production always runs as declared. Overrides that cannot be decoded, are encoded against another manifest version, or exceed the permission are dropped and logged. They never fail the request.

### The override encoding

Overrides are encoded against the entries of the application. `GET /.cratis/availability/model` reports the entries with their version, beside the vocabulary and the overrides of the request itself:

```json
{
  "manifestVersion": "69cd5d8b63aa83f5",
  "entries": ["audience:Plus", "audience:Preview", "part:Fleet", "part:Fleet/Billing"]
}
```

The entries are the declared audiences sorted ordinal and prefixed `audience:`, followed by every module, feature and slice path sorted ordinal and prefixed `part:`. The version is the first 16 lowercase hexadecimal characters of the SHA-256 of the entries joined by a line feed, encoded as UTF-8.

The header value is `v1.<manifestVersion>.<bits>`. Every entry gets two bits in entry order, packed least significant bit first into bytes: `00` none, `01` on, `10` off, `11` reserved. The bytes are base64url encoded without padding, and trailing zero bytes may be left out. Switching `Plus` on and `Fleet/Billing` off for the entries above gives the byte `0x81`:

```text
x-cratis-availability-overrides: v1.69cd5d8b63aa83f5.gQ
```

A path covers everything beneath it, and off wins over on. `encode_overrides` and `decode_overrides` in `cratis_arc.availability` do the same in Python:

```python
from cratis_arc.availability import OverrideManifest, encode_overrides

manifest = OverrideManifest.of(["Plus", "Preview"], ["Fleet", "Fleet/Billing"])
encode_overrides(manifest, {"audience:Plus": "on", "part:Fleet/Billing": "off"})  # 'v1.69cd5d8b63aa83f5.gQ'
```

`/.cratis/availability/model` is a [discovery route](introspection.md): anonymous in Development, and for authenticated callers elsewhere. The host-wide `POST /.cratis/availability/overrides` of earlier versions is gone; a tool such as Lens sends the header with each request instead.

## The availability manifest

`cratis-arc build` writes `availability.json`, a `cratis-availability-manifest` version 1 document with the audiences, blocks, conditions, context values, scopes and parts. It goes to the folder in `[tool.cratis-arc] availability`, or else `ArcOptions.metadata_directory`; with neither, or without the extension, the step does nothing.

```toml
[tool.cratis-arc]
app = "harbor.app:arc"
availability = "metadata"
```

`cratis_arc.availability.manifest.write_manifest(arc, directory)` writes it from code.

## The availability tree

Clients ask about a module, a feature, a sub-feature or a slice as well as about a command or query. The server lists only the parts that are not available, and a gate or suspension on a level closes every part below it, so a client derives a level from its parts: it is available when at least one part below it is. For that it needs the structure of the application. Set `availability_tree` to a file and `cratis-arc build` writes it:

```toml
[tool.cratis-arc]
availability_tree = "frontend/src/generated/availability.ts"
```

```typescript
export const availability = {
    Fleet: {
        Vessels: {
            Dock: { DockVessel: 'Fleet.Vessels.Dock.DockVessel' }
        }
    }
} as const;
```

The levels are the slice location the proxies carry (a feature with sub-features, `Commercial.Packages`, is one level for each name), and the leaves are named by what the server reports. `isAvailable` and `reason` are members of every node on the client, so a level or part cannot be named like that; the build stops and says which. It is optional and written only when the key is set. React clients pass it to `useAvailability`.

## Related

- [Authorization and identity](authorization-and-identity.md): who may use what exists.
- [Proxy generation](proxy-generation.md#build-steps) for `cratis-arc build`.
- [Results](results.md#statuses).
