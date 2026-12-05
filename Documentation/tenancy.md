---
title: Tenancy
description: Resolve the tenant of each request in Arc for Python from a header, query, claim, subdomain or function, and keep tenant data apart in MongoDB and Chronicle.
---

Every command and query in Arc for Python runs for a tenant. A resolver picks the tenant of each request, and the integrations use it: [MongoDB](mongodb.md) chooses the tenant's database, and [Chronicle](chronicle.md) the tenant's namespace. When nothing selects a tenant, the tenant is `Default`.

## Choose a resolver

```python
from cratis_arc import Arc, ArcOptions, TenancyOptions

arc = Arc("Library", packages=["library"], options=ArcOptions(tenancy=TenancyOptions(resolver="claim")))
```

| `resolver` | The tenant is |
| --- | --- |
| `"header"` (default) | the `x-cratis-tenant-id` header; rename it with `header=` |
| `"query"` | the `tenantId` query-string value; rename it with `query_parameter=` |
| `"claim"` | the `tenant_id` claim of an authenticated caller; rename it with `claim_type=` |
| `"subdomain"` | the first label of a host under `base_domain` (`acme.library.example` with `base_domain="library.example"`), else the header |
| `"fixed"` or `"development"` | always `tenant_id` (default `development`) |
| a function | whatever `(TenantRequest) -> str \| None` returns |

```python
from cratis_arc import TenancyOptions, TenantRequest


def from_path_or_header(request: TenantRequest) -> str | None:
    return request.headers.get("x-tenant") or request.query.get("tenant")


options = ArcOptions(tenancy=TenancyOptions(resolver=from_path_or_header))
```

A `TenantRequest` has `headers` (lowercase names), `query`, `host` and the authenticated `principal`. `"subdomain"` without a `base_domain` raises when the options are created.

## Selecting is not authorizing

A header, a query value or a host is chosen by the caller, so resolving a tenant from it proves nothing about the caller's membership. Check membership in a [policy](authorization-and-identity.md#policies), or resolve from a claim your identity provider issues:

```python
def member_of_tenant(context: ArcContext) -> bool | str:
    return context.principal.claim("tenant_id") == context.tenant_id or "Not a member of this tenant"


arc.authorize_namespace("Library", policies=[member_of_tenant])
```

## Use the tenant

`context.tenant_id` holds it, for any handler, validator, policy or query that asks for `ArcContext`; `context.is_default_tenant` tells whether it is `Default`. Services an integration resolves are already scoped to it:

| Integration | Tenant `Default` | Tenant `acme` |
| --- | --- | --- |
| [MongoDB](mongodb.md) | database `library` | database `library+acme` |
| [Chronicle](chronicle.md) | namespace `Default` | namespace `acme` |

Both mappings can be replaced: `MongoDB(database_resolver=...)` and `Chronicle(namespace_for_tenant=...)`.

In process, give the tenant to `arc.context(tenant_id="acme")`, or use `Scenario(...).in_tenant("acme")` in [tests](testing.md). Lens lists the tenants of [`arc.development_tenants`](authorization-and-identity.md#development-users-and-tenants) and sends the header.

## Related

- [Configuration](configuration.md) for every `TenancyOptions` field.
- [Availability](availability.md): audiences granted per tenant.
