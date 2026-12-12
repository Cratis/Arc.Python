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

arc = Arc("Harbor", packages=["harbor"])
arc.with_rehearsal(
    "Staging",
    description="Against partners' test systems",
    grants=["Preview"],
    suspends=["Payments/Settlement"],
)
```

| Argument | Meaning |
| --- | --- |
| `name` | Starts with a letter, followed by up to 31 letters, digits or dashes. Unique without regard to case. `Production` and `Main` are reserved |
| `description` | What the rehearsal is for, shown by tooling |
| `grants` | Audiences every caller holds while in the rehearsal, on top of their real grants |
| `suspends` | Module, feature or slice paths suspended in the rehearsal. A suspension can never be overridden |

An invalid or reserved name raises `InvalidRehearsalName`, and a second rehearsal with the same name raises `DuplicateRehearsal`, when it is declared.

`GET /.cratis/rehearsals` lists the declared rehearsals for tooling. It is a [discovery route](introspection.md): anonymous in Development, and for authenticated callers elsewhere.

```json
[{"name": "Staging", "description": "Against partners' test systems", "grants": ["Preview"], "suspends": ["Payments/Settlement"]}]
```

## How a request runs in a rehearsal

A request asks for a rehearsal with the `x-cratis-rehearsal` header. Arc resolves it once per request, after authentication, for HTTP requests, WebSocket handshakes and server-sent event streams alike:

| Host | What Arc accepts |
| --- | --- |
| Development | The header as sent, so tooling such as Lens can select a rehearsal |
| Any other environment | The header when `allow_rehearsal_switching` is on and the switching policy allows the caller |

A request that asks for a rehearsal it may not use is refused with `403 Forbidden`, and a WebSocket handshake is closed with `1008`. It is never silently run in production instead. The header must be sent once, with a declared name; the name is matched without regard to case. The `x-cratis-branch` header is never read.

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

arc = Arc(
    "Harbor",
    options=ArcOptions(
        switching=SwitchingOptions(
            allow_rehearsal_switching=True, rehearsal_roles=["Tester"], override_permission="narrow"
        )
    ),
)
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `allow_tenant_switching` | `False` | Callers may switch between the tenants they belong to; reported by `/.cratis/me` |
| `allow_rehearsal_switching` | `False` | Callers may select a declared rehearsal: the application lock |
| `rehearsal_roles` | empty | Roles a caller needs to select a rehearsal, as a list or comma-separated. Empty lets every authenticated caller select one |
| `override_permission` | `"none"` | How far callers may [override availability](availability.md#rehearsal-presets-and-availability-overrides): `"none"`, `"narrow"` (switch off only) or `"widen"` (switch on and off) |
| `override_roles` | empty | Roles a caller needs to get `override_permission`. Empty gives it to every authenticated caller |

Anonymous callers can never select a rehearsal or override availability outside Development.

For a decision the settings cannot express, give Arc your own policy. It has two methods, each sync or async. Arc checks the application lock, `allow_rehearsal_switching`, before it asks the policy:

```python
from cratis_arc import Principal
from cratis_arc.rehearsals import OverridePermission, Rehearsal


class Testers:
    def can_select_rehearsal(self, principal: Principal, rehearsal: Rehearsal) -> bool:
        return principal.is_in_role("Tester") and rehearsal.name == "Staging"

    def override_permission_for(self, principal: Principal) -> OverridePermission:
        return OverridePermission.NARROW


arc.use_switching_policy(Testers())
```

## Confirming a selection for AuthProxy

AuthProxy confirms a selection by calling Arc with the identity of the caller:

```http
GET /.cratis/rehearsals/selectable?purpose=select&rehearsal=Staging
```

```json
{"rehearsals": ["Staging"], "overridePermission": "narrow"}
```

`purpose` is `select` when the caller selects a rehearsal now, and `revalidate` when AuthProxy checks that an earlier selection still holds. That way only real changes are audited. Any other `purpose` gets `400`. The endpoint requires an authenticated caller and is served only when `allow_rehearsal_switching` is on or `override_permission` is not `none`.

Arc for Python does not verify AuthProxy's signed forwarded identity proof. It evaluates the switching policy for every request, also behind AuthProxy. The headers AuthProxy writes after a confirmed selection therefore pass the same check that confirmed them.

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
| `switching.overrides` | The caller's override permission: `none`, `narrow` or `widen`. Always `widen` in Development |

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

## Auditing

Switching what a request runs in is audited. Arc records through its audit:

| Action | Event id | When |
| --- | --- | --- |
| `RehearsalSelectionConfirmed` | 9100 | AuthProxy confirms a selection with `purpose=select` and the caller may select the rehearsal |
| `RehearsalSelectionRefused` | 9101 | AuthProxy confirms a selection with `purpose=select` and the caller may not |
| `RehearsalRevalidationRefused` | 9102 | AuthProxy revalidates an earlier selection with `purpose=revalidate` and it no longer holds |
| `TenantSelectionConfirmed`, `TenantSelectionRefused`, `TenantRevalidationRefused` | 9103–9105 | Recorded by a host that confirms tenant selections; Arc for Python does not |
| `NonDefaultContextAccepted` | 9106 | A request runs in a rehearsal, accepted in Development or through the switching policy |
| `AvailabilityOverridesUsed` | 9107 | A request carries availability overrides the caller may apply |

Revalidations that still hold are not audited, so only real changes appear. Only a valid rehearsal name is recorded, so a caller cannot write arbitrary text into the trail. A failure to record is logged and never fails the request.

The default, `LoggingAudit`, writes a log entry in the `audit` logger at information level. The entry has the action's event id and the record's fields as `extra` attributes. With OpenTelemetry installed, it also adds a `cratis.audit` event to the current span. Every request span is tagged with `cratis.tenant`, `cratis.rehearsal` (absent for production) and `cratis.selection.elevated` (`true` in a rehearsal or with overrides).

The [Chronicle integration](chronicle.md#options) also appends an event per action, named like the action, to the event log of the tenant's production namespace. The caller is the event source. Register your own audit with `arc.use_audit(...)`; it has one method, `record(record: AuditRecord)`, sync or async.

## Related

- [Availability](availability.md#rehearsal-presets-and-availability-overrides) for presets, overrides and their encoding.
- [Authorization and identity](authorization-and-identity.md#identity) for `/.cratis/me`.
- [Limits and gaps](limits-and-gaps.md) for what Arc for Python does not do for rehearsals yet.
