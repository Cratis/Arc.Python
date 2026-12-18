---
title: Configuration
description: Reference for ArcOptions, TenancyOptions, QueryHealthOptions, the environment variables and the fixed limits of Arc for Python, with every default value.
---

An Arc for Python application is configured in code, with the options it is created with. Nothing is read from files at run time; the CLI reads `[tool.cratis-arc]` in `pyproject.toml` (see [Proxy generation](proxy-generation.md#configure-the-project)).

```python
from cratis_arc import Arc, ArcOptions, TenancyOptions

arc = Arc(
    "Library",
    packages=["library"],
    options=ArcOptions(route_prefix="api", tenancy=TenancyOptions(resolver="claim")),
)
```

## Arc

`Arc(name="Arc", *, packages=(), options=None, extensions=())`

| Argument | |
| --- | --- |
| `name` | The application's name: the default Chronicle event store and the event model project |
| `packages` | The packages whose modules are imported to find commands, read models and queries |
| `options` | `ArcOptions`; defaults to `ArcOptions()` |
| `extensions` | Extensions to `use`, such as `MongoDB(...)` or `Chronicle(...)` |

## ArcOptions

| Option | Default | |
| --- | --- | --- |
| `route_prefix` | `"api"` | Prefix of command and query routes |
| `segments_to_skip` | `1` | Leading namespace segments left out of routes, proxy folders, the structure and availability paths |
| `environment` | `CRATIS_ENVIRONMENT`, then `ARC_ENVIRONMENT`, else `"Production"` | `"Development"` turns on exception detail, anonymous discovery, and rehearsals and availability overrides from headers |
| `introspection` | `None` | `"anonymous"`, `"authenticated"` or `False`; `None` is anonymous in Development and authenticated elsewhere. See [Introspection](introspection.md) |
| `trust_forwarded_identity_headers` | `None` | Authenticate from `x-ms-client-principal` headers; `None` trusts them in Development only |
| `forwarded_identity` | `None` | Verify the identity AuthProxy forwards and signs: `ForwardedIdentityOptions(audience, keys)`. See [Signed forwarded identity](authorization-and-identity.md#signed-forwarded-identity) |
| `forwarded_identity_v2` | `None` | Verify AuthProxy's ES256 signed forwarded identity v2 instead: `ForwardedIdentityV2Options(resource, audience, realm_issuer, public_keys, nonce_store, person_directory)`. Not together with `forwarded_identity`. See [Signed forwarded identity v2](authorization-and-identity.md#signed-forwarded-identity-v2) |
| `forwarded_identity_client_certificate` | `None` | Read forwarded identity only from a connection on which AuthProxy presents its client certificate: `ForwardedIdentityClientCertificateOptions(required, trusted_certificate_authorities_path, allowed_dns_names, reload_interval=60.0)`. Required by `forwarded_identity_v2`. See [Require AuthProxy's client certificate](authorization-and-identity.md#require-authproxys-client-certificate) |
| `on_behalf_of` | `None` | Verify the on-behalf sessions AuthProxy forwards: `OnBehalfOfOptions(issuer, audience, signing_keys)`. See [Acting on behalf of a user](authorization-and-identity.md#acting-on-behalf-of-a-user) |
| `require_authentication_by_default` | `False` | Require an authenticated caller for everything not marked `allow_anonymous` |
| `correlation_header` | `"X-Correlation-ID"` | The correlation id header |
| `query_http_method` | `True` | Serve the RFC `QUERY` method beside `GET` on query routes |
| `observable_keep_alive_ms` | `25000` | Keep-alive interval of the observable query hubs; `0` turns it off |
| `single_request_subscribe` | `False` | Allow a hub SSE GET to carry its [initial subscription](observable-queries.md#single-request-sse-subscribe) |
| `allowed_websocket_origins` | `None` | Additional origins trusted for single-request SSE subscribe; the request's own origin is already trusted |
| `observable_wait_timeout_seconds` | `30.0` | Default wait of `waitForFirstResult`; a request can ask for up to 300 seconds |
| `query_health` | `QueryHealthOptions()` | Who may read `/.cratis/queries/health` |
| `tenancy` | `TenancyOptions()` | How the tenant of a request is resolved |
| `display_names` | `"pascal_case"` | How declared ids are shown in the structure and the event model: `"pascal_case"`, `"kebab_case"`, `"as_declared"` or a function |
| `event_model` | `None` | Serve the [event model explorer](event-model.md); `None` serves it in Development |
| `event_model_strict` | `False` | Fail the event model build when the model is incomplete |
| `metadata_directory` | `None` | Where `cratis-arc build` writes the event model and the availability manifest; `None` is `.cratis` in the first package |
| `switching` | `SwitchingOptions()` | What callers may switch: rehearsals and tenants. Everything is off. See [Rehearsals](rehearsals.md#switching-settings) |

### Environment

To opt in to Development, pass `ArcOptions(environment="Development")` or set `CRATIS_ENVIRONMENT=Development` (or `ARC_ENVIRONMENT=Development`). If `environment` is omitted, Arc uses the first non-empty value from `CRATIS_ENVIRONMENT` and `ARC_ENVIRONMENT`, in that order, or defaults to `Production`. The comparison with `Development` ignores case. Arc ignores `ASPNETCORE_ENVIRONMENT` and `ENVIRONMENT` and logs a warning when an application is built in Development.

| | Development | Any other environment |
| --- | --- | --- |
| Exception messages and stack traces in results | Yes | A generic message |
| Discovery routes and the event model explorer | Anonymous | Authenticated callers |
| Forwarded identity headers | Trusted | Not trusted |
| Query health | Anyone | Authenticated callers |
| Rehearsals and availability overrides from headers | Accepted, overrides may widen | Only as the [switching settings](rehearsals.md#switching-settings) allow |
| User switching reported by `/.cratis/me` | Selectable | Fixed |
| Event model computed when not built | Yes | No |

Each row follows its own option when that option is set.

## TenancyOptions

| Option | Default | |
| --- | --- | --- |
| `resolver` | `"header"` | `"header"`, `"query"`, `"claim"`, `"subdomain"`, `"fixed"`, `"development"`, or a function `(TenantRequest) -> str \| None` |
| `header` | `"x-cratis-tenant-id"` | The header of `"header"` and the fallback of `"subdomain"` |
| `query_parameter` | `"tenantId"` | The query-string key of `"query"` |
| `claim_type` | `"tenant_id"` | The claim of `"claim"` |
| `base_domain` | `""` | The domain under which `"subdomain"` reads the first label; required for it |
| `tenant_id` | `"development"` | The tenant of `"fixed"` and `"development"` |

When nothing selects a tenant, it is `Default`. See [Tenancy](tenancy.md).

## QueryHealthOptions

| Option | Default | |
| --- | --- | --- |
| `require_authentication` | `None` | `None` requires an authenticated caller outside Development only |
| `roles` | `()` | When set, the caller must be authenticated and hold one of them, in every environment |

## Extensions

Each extension takes its own options:

- [MongoDB](mongodb.md#configure): `MongoDB(url=..., database=..., ...)`.
- [Chronicle](chronicle.md#options): `Chronicle(connection_string=..., event_store=..., ...)`.
- [Availability](availability.md): `AvailabilityExtension(definition=..., audience_source=..., suspension_source=...)`.

## Fixed limits

| Limit | Value | Exceeding it |
| --- | --- | --- |
| Request body of a command or `QUERY` request | 4 MiB | `400`, reason `malformedRequest` |
| WebSocket message to a hub | 64 KiB | The socket closes with `1009` |
| `waitForFirstResultTimeout` | 300 seconds | Capped |

## Related

- [Hosting](hosting.md) for running the application.
- [Proxy generation](proxy-generation.md#configure-the-project) for `[tool.cratis-arc]`.
