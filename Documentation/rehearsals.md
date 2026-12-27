---
title: Rehearsals
description: Declare rehearsals in Arc for Python, let authorized callers select one per request, and give it its own configuration, availability and audit trail.
---

Cratis needs one deployment: production. Parts of an application are switched on and off with [availability](availability.md). Some work still needs a stage to try things out: an integration against a partner's test system, or a set of parts switched on to try them.

A rehearsal is that stage inside the production deployment. The application declares it, an authorized caller selects it per request, and every request runs in production unless it asks for a rehearsal.

| Facet | What it changes |
| --- | --- |
| Configuration | Values set for the rehearsal; production values apply when none is set |
| Availability | A preset of granted audiences and suspended parts, on top of production |
| Data | An isolated event store, with read models overlaying production's. Not available in Arc for Python yet; see [Limits and gaps](limits-and-gaps.md) |

The word "environment" is deliberately not used. It names a deployment target, which is exactly what a rehearsal is not.

## Declare rehearsals

```python
from cratis_arc import Arc
from cratis_arc.rehearsals import RehearsalOverrides

arc = Arc("Harbor", packages=["harbor"])
arc.add_policy("RehearsalUsers", lambda principal: principal.is_in_role("Tester") or principal.is_in_role("Developer"))
arc.with_rehearsal(
    "Staging",
    description="Against partners' test systems",
    available_for="Rehearsers",
    authorize="RehearsalUsers",
    overrides=RehearsalOverrides.allow("narrow", available_for="Testers", authorize="RehearsalUsers"),
    grants=["Preview"],
    suspends=["Payments/Settlement"],
)
```

| Argument | Meaning |
| --- | --- |
| `name` | Starts with a letter, followed by up to 31 letters, digits or dashes. Unique without regard to case. `Production` and `Main` are reserved |
| `description` | What the rehearsal is for, shown by tooling |
| `available_for` | Audiences of which a caller must hold one to select the rehearsal. See [Who may select a rehearsal](#who-may-select-a-rehearsal) |
| `available` | Further [availability gates](availability.md), every one of which must hold, such as `gate_of(not_="Contractors")` |
| `authorize` | The policy a caller must satisfy to select the rehearsal: the name of a policy added with `arc.add_policy`, or a policy itself |
| `overrides` | Who may [override availability](#availability-overrides-inside-a-rehearsal) inside the rehearsal, and how far |
| `allow_merge` | Let Chronicle merge the rehearsal into production. Off unless opted in. See [Data in a rehearsal](#data-in-a-rehearsal) |
| `grants` | Audiences every caller holds while in the rehearsal, on top of their real grants |
| `suspends` | Module, feature or slice paths suspended in the rehearsal. A suspension can never be overridden |

An invalid or reserved name raises `InvalidRehearsalName`, and a second rehearsal with the same name raises `DuplicateRehearsal`, when it is declared.

`GET /.cratis/rehearsals` lists the declared rehearsals for tooling, with the caller's `access` to each. It is a [discovery route](introspection.md): anonymous in Development, and for authenticated callers elsewhere.

```json
[{"name": "Staging", "description": "Against partners' test systems", "grants": ["Preview"], "suspends": ["Payments/Settlement"], "access": "not-available"}]
```

| `access` | Meaning | Who to ask |
| --- | --- | --- |
| `selectable` | The caller may select the rehearsal | |
| `not-available` | The rehearsal is not available to the caller: the caller holds none of its audiences | The operator, who grants audiences |
| `forbidden` | The caller does not satisfy the rehearsal's policy, the rehearsal declares no gate, or the application does not allow rehearsal switching | The application owner |

## How a request runs in a rehearsal

A request asks for a rehearsal with the `x-cratis-rehearsal` header. Arc resolves it once per request, after authentication, for HTTP requests, WebSocket handshakes and server-sent event streams alike:

| Host | What Arc accepts |
| --- | --- |
| Development | The header as sent, so tooling such as Lens can select a rehearsal |
| Behind AuthProxy (`forwarded_identity`) | What AuthProxy's signed `v3` proof covers; see [Confirming a selection for AuthProxy](#confirming-a-selection-for-authproxy) |
| Any other environment | The header when `allow_rehearsal_switching` is on and the caller [may select the rehearsal](#who-may-select-a-rehearsal) |

An [on-behalf session](authorization-and-identity.md#acting-on-behalf-of-a-user) is pinned: it runs only in the rehearsal a `v3` proof carries, and a rehearsal header it sends itself is refused as `not-proven`, in Development too.

A request that asks for a rehearsal it may not use is refused with `403 Forbidden` and a body that says why. A WebSocket handshake is closed with `1008`. The request is never silently run in production instead. The header must be sent once, with a declared name; the name is matched without regard to case. The `x-cratis-branch` header is never read.

```json
{"refusal": "not-available"}
```

| `refusal` | Why |
| --- | --- |
| `not-available` | The rehearsal is not available to the caller. Ask the operator |
| `forbidden` | The caller does not satisfy the rehearsal's policy, or the rehearsal declares no gate. Ask the application owner |
| `switching-not-allowed` | The application does not allow rehearsal switching |
| `undeclared` | No rehearsal of that name is declared, or the header is malformed |
| `not-proven` | Behind AuthProxy, no signed proof covers the rehearsal |

### Expecting a rehearsal

A client can state the rehearsal it expects to run in with the `x-cratis-expected-rehearsal` header: a rehearsal name, or `production`. Arc checks it once the rehearsal is resolved and allowed, before the request is audited and before any handler runs. When the request runs in another rehearsal, Arc refuses it with `409 Conflict` and names the rehearsal the request runs in, so a page loaded in one rehearsal never writes into another after a switch:

```json
{"refusal": "rehearsal-mismatch", "effective": "production"}
```

The value is matched without regard to case or surrounding whitespace. Without the header, the request makes no claim and runs as before. An empty value or a header sent more than once is a mismatch. The header never selects a rehearsal; `x-cratis-rehearsal` does. A rehearsal that is refused is answered with its `403` first. A WebSocket handshake that expects another rehearsal is closed with `1008`.

Code reads the rehearsal from the context, or asks for a `RehearsalContext`:

```python
from cratis_arc import ArcContext, command
from cratis_arc.rehearsals import RehearsalContext
from pydantic import BaseModel


@command
class SettleInvoice(BaseModel):
    def handle(self, rehearsal: RehearsalContext, context: ArcContext) -> None:
        if not rehearsal.is_production:
            print(f"Rehearsing in {rehearsal.name} for {context.tenant_id}")
```

Outside a request, `current_rehearsal()` gives the rehearsal of the current work. Work that is not a request, such as a job, enters a rehearsal in code. In process, a context can carry one too:

```python
with arc.enter_rehearsal("Staging"):
    await arc.execute(SettleInvoice())

await arc.execute(SettleInvoice(), arc.context(rehearsal="Staging"))
```

## Switching settings

Switching is off by default, so production is safe until the application opens it. Configure it in `ArcOptions.switching`:

```python
from cratis_arc import Arc, ArcOptions
from cratis_arc.rehearsals import SwitchingOptions

arc = Arc("Harbor", options=ArcOptions(switching=SwitchingOptions(allow_rehearsal_switching=True)))
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `allow_tenant_switching` | `False` | Callers may switch between the tenants they belong to; reported by `/.cratis/me` |
| `allow_rehearsal_switching` | `False` | Callers may select a declared rehearsal: the application lock |
| `rehearsal_roles` | none | Deprecated. A comma-separated string or a list of roles. Outside Development, a caller that passes the lock and the rehearsal's gates must also hold one of them. It only narrows: it never opens a rehearsal |
| `override_permission`, `override_roles` | `none`, none | Deprecated and ignored. They grant nothing; Arc logs one startup warning when either is set |

Who may select each rehearsal, and who may override availability inside it, is declared on the rehearsal. Declare it there (`available_for`, `authorize`) rather than with `rehearsal_roles`.

`rehearsal_roles` binds from configuration like the other settings (`RehearsalRoles`, or `Switching__RehearsalRoles` in the environment). Entries are trimmed and blank ones dropped; when none remain, or the value is `null`, the setting adds no requirement. A `rehearsal_roles` that is neither a string nor a list or tuple of strings (a set, bytes, a number or a mapping) stops the application at startup (`InvalidSwitchingConfiguration`) rather than being dropped. If it is changed to such a value after startup, every rehearsal selection is refused. A caller refused by the roles gets `forbidden`, and the rehearsal is left out of what `/.cratis/rehearsals/selectable` lists. A Development host ignores the roles. Applications that still configure `rehearsal_roles` are restricted again, as they were before 1.4.0: callers without a configured role are refused.

## Who may select a rehearsal

Selecting a rehearsal is gated the way commands and queries are: availability first ("is it there for you"), then authorization ("are you allowed"). Outside Development a caller may select a rehearsal when all of these hold:

1. The application allows rehearsal switching: `allow_rehearsal_switching`.
2. Behind AuthProxy, its operator lock is open.
3. The rehearsal is available to the caller: `available_for` and `available`.
4. The caller satisfies the rehearsal's policy: `authorize`.
5. When the deprecated `rehearsal_roles` is set, the caller holds one of the roles. This only narrows.

The caller's audiences are evaluated as in production: tenant, user and system grants only. Neither the rehearsal's own `grants` nor audiences granted at the rehearsal level count, so a rehearsal cannot grant access to itself. Availability needs the [availability extension](availability.md); without it, a rehearsal that is available for audiences is available to nobody.

| Declared | Who may select the rehearsal outside Development |
| --- | --- |
| Neither availability nor `authorize` | Nobody |
| Availability only | Authenticated callers it is available to |
| `authorize` only | Callers who satisfy the policy |
| Both | Authenticated callers it is available to who also satisfy the policy |

A policy is the same kind of policy [commands and queries use](authorization-and-identity.md): it returns `True` to allow, and `False` or a reason to deny. It can ask for the `Principal`, the `ArcContext` or the `Rehearsal`. It runs in production. A policy name that is not added, or a policy that raises, allows nobody and is logged.

For a decision the declarations cannot express, give Arc your own switching policy. It has two methods, each sync or async. Arc checks the application lock, `allow_rehearsal_switching`, before it asks the policy:

```python
from cratis_arc import ArcContext
from cratis_arc.rehearsals import OverridePermission, Rehearsal, RehearsalAccess


class Testers:
    def access_to(self, context: ArcContext, rehearsal: Rehearsal) -> RehearsalAccess:
        if context.principal.is_in_role("Tester") and rehearsal.name == "Staging":
            return RehearsalAccess.SELECTABLE
        return RehearsalAccess.FORBIDDEN

    def override_permission_for(self, context: ArcContext, rehearsal: Rehearsal) -> OverridePermission:
        return OverridePermission.NARROW


arc.use_switching_policy(Testers())
```

## Availability overrides inside a rehearsal

A caller can [override availability](availability.md#rehearsal-presets-and-availability-overrides) for its own requests: switch parts and audiences off (`narrow`) or on and off (`widen`). Outside Development, overrides are only possible inside a rehearsal that declares them, for callers who pass its gates. Production always runs as declared, and overrides sent with a production request are dropped.

```python
RehearsalOverrides.allow("narrow", available_for="Testers", authorize="RehearsalUsers")
```

The override gates work like the rehearsal's own: availability evaluated as in production, then the policy, and with neither nobody gets the permission. In Development every caller may override both ways, with or without a rehearsal.

## Confirming a selection for AuthProxy

AuthProxy confirms a selection by calling Arc with the identity of the caller:

```http
GET /.cratis/rehearsals/selectable?purpose=select&rehearsal=Staging
```

```json
{"rehearsals": ["Staging"], "overridePermission": "narrow"}
```

`rehearsals` lists every rehearsal the caller may select. `overridePermission` is the caller's permission inside the rehearsal named in `rehearsal`, and `none` without one. When the caller may not select that rehearsal, the answer says why in `refusal`, with the values of a [refused request](#how-a-request-runs-in-a-rehearsal):

```json
{"rehearsals": [], "overridePermission": "none", "refusal": "not-available"}
```

`purpose` is `select` when the caller selects a rehearsal now, and `revalidate` when AuthProxy checks that an earlier selection still holds. That way only real changes are audited. Any other `purpose` gets `400`. The endpoint requires an authenticated caller and is served only when `allow_rehearsal_switching` is on.

Behind AuthProxy, with [`forwarded_identity`](authorization-and-identity.md#signed-forwarded-identity) configured, Arc trusts only what AuthProxy's signed proof covers. AuthProxy writes `x-cratis-rehearsal`, the overrides and their permission itself after a confirmed selection, and a `v3` proof covers all three. A request runs in the rehearsal the proof covers, with the overrides it covers as far as the proven permission goes. A rehearsal header that no proof covers is refused with `{"refusal": "not-proven"}`, and overrides no proof covers are dropped. AuthProxy strips these headers from the callers' requests.

## What `/.cratis/me` reports

`/.cratis/me` adds the current rehearsal and what the caller can switch:

```json
{"id": "u1", "name": "Ada", "rehearsal": "Staging", "switching": {"tenant": "fixed", "rehearsal": "selectable", "user": "fixed", "overrides": "narrow"}}
```

| Field | Values |
| --- | --- |
| `rehearsal` | The current rehearsal, or `null` for production |
| `switching.tenant` | `selectable` in Development or with `allow_tenant_switching`, otherwise `fixed` |
| `switching.rehearsal` | `fixed` when no rehearsal is declared. `selectable` when the caller may select one, which is always so in Development. Otherwise `not-allowed` |
| `switching.user` | `selectable` in Development only. User switching is never possible elsewhere |
| `switching.overrides` | The caller's override permission in the current rehearsal: `none`, `narrow` or `widen`. `none` in production, and always `widen` in Development |

Arc does not serve `/.cratis/switching`: AuthProxy answers it. A tool that gets `404` there knows it reaches the application directly.

## Configuration per rehearsal

A rehearsal often talks to other systems than production, such as a partner's sandbox instead of its live API. Its configuration lives beside the production key, under `rehearsals:<Name>:<key>`:

```python
from cratis_arc.rehearsals import RehearsalConfiguration

arc.use_configuration(
    {
        "PartnerApi": {"BaseUrl": "https://api.partner.com", "Timeout": 30},
        "rehearsals": {"Staging": {"PartnerApi": {"BaseUrl": "https://sandbox.partner.com"}}},
    }
)

# Or from environment variables: PartnerApi__BaseUrl, rehearsals__Staging__PartnerApi__BaseUrl
arc.use_configuration(RehearsalConfiguration.from_environment())
```

The production key is unchanged. A rehearsal always falls back to production key by key, so `Staging` uses the sandbox URL and production's timeout. Keys and rehearsal names are matched without regard to case.

Bind options for production and every rehearsal, and a handler that asks for them gets the options of the rehearsal it runs in. A Pydantic model, a dataclass or a class taking keyword arguments binds `BaseUrl` to `base_url`:

```python
from dataclasses import dataclass


@dataclass
class PartnerApiOptions:
    base_url: str = ""
    timeout: int = 0


arc.add_rehearsal_options(PartnerApiOptions, "PartnerApi")
```

A client that holds its configuration, such as an HTTP client with a base address or credentials, needs one instance per rehearsal. Arc creates it once for production and once for each rehearsal that is used, from the section as that rehearsal sees it:

```python
arc.add_per_rehearsal(PartnerClient, "PartnerApi", lambda section: PartnerClient(section["BaseUrl"]))
```

A handler that asks for `PartnerClient` gets the instance of its rehearsal. One that asks for `PerRehearsal[PartnerClient]` gets them all, through `for_rehearsal(name)` and `current`, which a job that handles work for a rehearsal uses. Instances with `close` or `aclose` are closed on shutdown. Read raw values by asking for `RehearsalConfiguration`, with `get(key, rehearsal)` and `section(key, rehearsal)`.

At startup Arc logs, at information level, each registration that has no section of its own in a rehearsal and uses production's configuration there. It is information only: falling back to production is often what you want.

## Data in a rehearsal

With the [Chronicle integration](chronicle.md), a rehearsal has data of its own. What a request in the rehearsal appends lands in the rehearsal's event store, never in production's. Its reactors run with the rehearsal's configuration, and with [MongoDB](mongodb.md) its read models start from production's.

### Events go to the rehearsal's event store

Chronicle keeps a rehearsal's events in an event store of its own, addressed as a namespace next to the tenant's: the rehearsal `Staging` of the tenant `acme` is `acme~staging`, and of the default tenant `Default~staging`. Arc resolves the event store of the work from its tenant and its rehearsal, so a command needs nothing to run in a rehearsal. Sent with `x-cratis-rehearsal: Staging`, a command appends its events to the event log of `Staging`, and an `EventStore`, `EventSequence` or read model it asks for is the rehearsal's. Chronicle records the rehearsal on the event's context:

```python
from cratis_chronicle import EventContext, reactor


@reactor
class RegistrationLog:
    def registered(self, event: PartnerRegistered, context: EventContext) -> None:
        logger.info("%s registered in %s", event.name, context.rehearsal or "production")
```

`EventContext.rehearsal` is `None` for production, and `EventContext.branch` names the branch an event belongs to, if any. The [audit trail](#auditing) always stays in the tenant's production namespace.

### Registering the rehearsals with Chronicle

Chronicle keeps a catalog of rehearsals per namespace. Arc registers every declared rehearsal in it, with its `allow_merge` setting:

- When the application starts, in the default namespace. Arc also opens each rehearsal's event store then, so its reactors and projections pick up where they left off without waiting for a request.
- The first time work runs in a rehearsal of any other tenant.

Merging is off unless the declaration opts in with `allow_merge=True`. Registration never fails the work: when Chronicle cannot be reached, Arc logs a warning and tries again on the next use, and Chronicle registers a rehearsal it does not know yet, with merging off, the first time something is appended to it.

### Reactors run in the rehearsal of their events

Chronicle delivers the events of a rehearsal to the reactors of the rehearsal's event store. Arc starts them in the rehearsal, never in the request that happened to open the event store, so a reactor resolves its dependencies as work in the rehearsal would. Register the reactor as a service so Arc creates it with its dependencies:

```python
from dataclasses import dataclass

from cratis_chronicle import reactor


@dataclass
class PartnerApiOptions:
    base_url: str = ""


@reactor
class PartnerNotifier:
    def __init__(self, partner_api: PartnerApiOptions) -> None:
        # https://sandbox.partner.com in Staging, https://api.partner.com in production.
        self.base_url = partner_api.base_url


arc.add_rehearsal_options(PartnerApiOptions, "PartnerApi")
arc.services.add_transient(PartnerNotifier)
```

A handler that asks for `current_rehearsal()` sees the rehearsal, and a command it runs with `arc.execute` appends to the rehearsal's event store.

### Read models in a rehearsal

Chronicle keeps the read models of a rehearsal next to production's, in the same database, with the rehearsal's lowercased name as a suffix: the `accounts` collection of `Staging` is `accounts~staging`. The rehearsal holds only the instances it has changed, created or removed. With MongoDB, a query in the rehearsal reads the rehearsal's read models on top of production's, without changing the query:

| Instance | What the query sees |
| --- | --- |
| Only in production | Production's |
| Changed in the rehearsal | The rehearsal's, filtered on what the rehearsal has |
| Created in the rehearsal | The rehearsal's |
| Removed in the rehearsal | Nothing |

Every `find`, `find_one`, `find_by_id`, `count` and paged query of a `Collection[T]` Arc gives the work runs as one aggregation: production's documents less those the rehearsal removed, unioned with the rehearsal's (`$unionWith`), one document per `_id` with the rehearsal's first (`$group`). The query's filter, sort, skip and limit apply after that, so pages and totals count the read models the rehearsal sees. Writes go to production's collection, and the driver's collection from `get()` is production's.

An observable query in a rehearsal watches production's collection, the rehearsal's and the record of what the rehearsal removed, and reads the overlaid collection again when any of them changes.

Chronicle records what a rehearsal or branch removed with its event store data, and Arc reads it from there:

| | MongoDB |
| --- | --- |
| Rehearsal | `branch-tombstones` in the rehearsal's own database, `{database}+es+{namespace}~{rehearsal}` |
| Branch of production | `branch-tombstones~{branch}` in `{database}+es+{namespace}` |
| Branch of a rehearsal | `branch-tombstones~{branch}` in the rehearsal's database |

`{database}` is the `database` of the MongoDB integration, `{namespace}` the tenant (`Default` for the default tenant), `{rehearsal}` the rehearsal's lowercased name and `{branch}` the branch's suffix. If your Chronicle keeps tombstones elsewhere, pass `tombstones=` to `MongoDB` for a locator that receives the layer suffix as a string (the lowercased rehearsal name for a rehearsal alone), or `layer_tombstones=` for one that receives the `ReadModelOverlayLayer` itself. Move v1.5 locators that use `branch` or `rehearsal` fields to `layer_tombstones=`.

### Branches

A branch is a temporary fork of the event store, for long-running processes and simulations: what is appended to it stays out of production until it is merged. Ask for `Branches` from `cratis_arc_chronicle`, in a command handler, a query, `provide` or a service, to start one with your own id, a lease and tags:

```python
from datetime import timedelta

from cratis_arc import command
from cratis_arc_chronicle import Branches
from cratis_chronicle.branches import BranchLease
from pydantic import BaseModel


@command
class SimulatePrice(BaseModel):
    simulation_id: str
    product_id: str
    price: float

    async def handle(self, branches: Branches) -> None:
        lease = BranchLease(duration=timedelta(hours=4), grace_period=timedelta(days=1))
        branch = await branches.start("Simulation", self.simulation_id, lease, tags=["pricing"])
        simulation = await branches.event_store_of(branch)
        await simulation.event_log.append(self.product_id, PriceChanged(self.price))
```

`Branches` works on the catalog of the tenant's production namespace: `start`, `get`, `get_open`, and for rehearsals `register_rehearsal`, `for_rehearsal` and `merge_rehearsal`. The branch it returns is the Chronicle client's: `renew()` extends the lease, `discard()` ends it, and `merge()` appends its events to its origin. The lease is required; there is no default and no upper limit.

- A branch started while the work runs in a rehearsal is a branch of that rehearsal and sees the rehearsal, not production. Pass `rehearsal=` to start one of another rehearsal.
- Work that runs in a branch cannot start another branch: Arc raises `BranchCannotStartInABranch`.
- A branch is never selected by a caller: Arc ignores the `x-cratis-branch` header. Asking for the client's `cratis_chronicle.branches.Branches` gives Arc's `Branches` too.

To work in a branch, enter it. In the block, the `EventStore`, `EventSequence` and `ReadModels` the work resolves, and what its commands append to, are the branch's, and every `Collection[T]` reads the branch's read models through the branch's overlay:

```python
async def simulated_prices(branches: Branches, prices: Collection[Price], simulation_id: str) -> list[Price]:
    branch = await branches.get("Simulation", simulation_id)
    with branches.enter(branch):
        return await prices.find()
```

A branch of production reads production as it was when the branch started, at its fork point: production's documents Chronicle last changed after it are left out, and the branch keeps the version it sees of those. A branch of a rehearsal reads the rehearsal as it is now. `branch_read_model_overlay(branch)` gives the overlay to enter with `enter_read_model_overlay` alone, for reading without working in the branch. Entering a branch of another tenant raises `BranchOfAnotherNamespace`. The reactors of a branch's event store run only when they opt in for the branch's name with Chronicle's `@runs_in_branch`, in the branch's origin with the branch entered.

`FakeEventStores` starts branches too: `stores.branches` holds them, a branch's events land in the fake store of its namespace and carry the branch.

## Auditing

Switching what a request runs in is audited. Arc records through its audit:

| Action | Event id | When |
| --- | --- | --- |
| `RehearsalSelectionConfirmed` | 9100 | AuthProxy confirms a selection with `purpose=select` and the caller may select the rehearsal |
| `RehearsalSelectionRefused` | 9101 | AuthProxy confirms a selection with `purpose=select` and the caller may not, or an authenticated caller's request asks for a rehearsal it may not select. The record carries the `refusal` |
| `RehearsalRevalidationRefused` | 9102 | AuthProxy revalidates an earlier selection with `purpose=revalidate` and it no longer holds. The record carries the `refusal` |
| `TenantSelectionConfirmed`, `TenantSelectionRefused`, `TenantRevalidationRefused` | 9103–9105 | Recorded by a host that confirms tenant selections; Arc for Python does not |
| `NonDefaultContextAccepted` | 9106 | A request runs in a rehearsal, accepted in Development or through the switching policy |
| `AvailabilityOverridesUsed` | 9107 | A request carries availability overrides the caller may apply |

Revalidations that still hold are not audited, so only real changes appear. Only a valid rehearsal name is recorded, and refused requests of anonymous callers or with a malformed header are not recorded, so a caller cannot write arbitrary text into the trail. A failure to record is logged and never fails the request.

The default, `LoggingAudit`, writes a log entry in the `audit` logger at information level. The entry has the action's event id and the record's fields as `extra` attributes. With OpenTelemetry installed, it also adds a `cratis.audit` event to the current span, with `cratis.audit.refusal` for a refusal. Every request span is tagged with `cratis.tenant`, `cratis.rehearsal` (absent for production) and `cratis.selection.elevated` (`true` in a rehearsal or with overrides).

The [Chronicle integration](chronicle.md#options) also appends an event per action, named like the action, to the event log of the tenant's production namespace. The caller is the event source. Register your own audit with `arc.use_audit(...)`; it has one method, `record(record: AuditRecord)`, sync or async.

## Related

- [Availability](availability.md#rehearsal-presets-and-availability-overrides) for presets, overrides and their encoding.
- [Authorization and identity](authorization-and-identity.md#identity) for `/.cratis/me`.
- [Limits and gaps](limits-and-gaps.md) for what Arc for Python does not do for rehearsals yet.
