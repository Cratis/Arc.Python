---
title: Introspection and Lens
description: The /.cratis discovery routes of Arc for Python that Lens and other tools read, who may call them in Development and production, and how to switch them off.
---

An Arc for Python application describes itself under `/.cratis`: its commands and queries with their schemas, its structure, its identity details schema, and the users and tenants to try it as. The [Lens](/tools/lens/) browser extension reads these routes to list and run commands and queries, and to switch the user and tenant.

## Discovery routes

| Route | Returns |
| --- | --- |
| `GET /.cratis/commands` | Every command: name, namespace, route, type, documentation summary and the JSON schema of its payload |
| `GET /.cratis/queries` | Every query: name, namespace, route, type, full name, documentation summary and the JSON schema of its arguments |
| `GET /.cratis/structure` | Modules, features and slices, with the commands and read models of each slice |
| `GET /.cratis/authorization` | The declared roles and the roles, policies and scopes of every command and query, see [declare roles as types](authorization-and-identity.md#declare-roles-as-types) |
| `GET /.cratis/identity-details/schema` | The JSON schema of the identity details, or `{}` |
| `GET /.cratis/users` | The [development users](authorization-and-identity.md#development-users-and-tenants) |
| `GET /.cratis/tenants` | The development tenants |
| `GET /.cratis/context` | The header that selects the tenant and the [headers Lens should send](authorization-and-identity.md#development-context) |
| `GET /.cratis/rehearsals` | The declared [rehearsals](rehearsals.md) and their presets |
| `GET /.cratis/availability/model` | The [availability](availability.md#the-override-encoding) vocabulary, the overrides of the request, and the entries overrides are encoded against |

```json
[{"name": "DockVessel", "namespace": "Fleet.Docking", "route": "/api/fleet/docking/dock-vessel", "type": "Harbor.Fleet.Docking.DockVessel", "documentationSummary": "", "payloadSchema": {"type": "object", "properties": {"vesselId": {"type": "string"}}, "required": ["vesselId"]}}]
```

Namespaces leave out the `segments_to_skip` leading segments, as routes do. In `/.cratis/structure`, `ArcOptions.display_names` decides how declared ids are shown.

## Who may call them

`ArcOptions.introspection` decides:

| Value | Discovery routes |
| --- | --- |
| `None` (default) | `"anonymous"` in Development, `"authenticated"` in any other environment |
| `"anonymous"` | Served to anyone |
| `"authenticated"` | Served to authenticated callers; an anonymous caller gets `401` |
| `False` | Not served: `404` |

So with `CRATIS_ENVIRONMENT=Development` Lens works without signing in, and in production an anonymous caller gets `401`. The [event model explorer](event-model.md#open-the-explorer) follows the same rule, and `False` switches it off too.

These routes are separate from the ones the frontend needs, which are always served: `/.cratis/me`, the [observable query hubs](observable-queries.md), `/.cratis/queries/health` (see [query health](observable-queries.md#query-health)) and `/.cratis/availability`.

## Use Lens

1. Run the application in Development: `CRATIS_ENVIRONMENT=Development uvicorn library.app:app`.
2. Open its page and the Lens popup. Lens recognizes the application by the `<Arc>` context of its React frontend, or by `/.cratis/commands` and `/.cratis/queries` on the page's origin.
3. To act as someone else, declare [development users and tenants](authorization-and-identity.md#development-users-and-tenants). Lens sends the user as forwarded identity headers and the tenant as `x-cratis-tenant-id`.

Lens signs in through the forwarded identity headers, so switching users works only where they are trusted: in Development by default, or with `ArcOptions.trust_forwarded_identity_headers=True` behind ingress that strips them. See [forwarded identity headers](authorization-and-identity.md#forwarded-identity-headers).

## Related

- [Configuration](configuration.md) for `introspection` and `display_names`.
- [Availability](availability.md#rehearsal-presets-and-availability-overrides) for availability overrides.
- [Rehearsals](rehearsals.md) for selecting a rehearsal.
