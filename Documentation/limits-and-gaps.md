---
title: Limits and gaps
description: What Arc for Python does not do yet, where it differs from Arc on .NET, and the known pitfalls to work around, so you can decide before you build on it.
---

Arc for Python implements the language-neutral [Arc HTTP contract](/arc/http-contract/), so `@cratis/arc`, `@cratis/arc.react`, Cratis Components and Lens work with it unchanged. It is younger than Arc on .NET and does not have all of it. This page lists what is missing and what to watch for. Each item was checked against the code; nothing here claims parity with Arc on .NET beyond the HTTP contract.

## Distribution

- The packages are not on PyPI. Install them from the Git repository; see [Get started](get-started.md#install).
- The Chronicle integration depends on the Chronicle for Python client, installed from a pinned commit.

## Not available

| Area | State |
| --- | --- |
| Relational databases | No SQL or ORM integration. Use [MongoDB](mongodb.md), or your own store through [services](dependency-injection.md) and any object with an async `page(context)` for paged queries |
| Observable queries over Chronicle read models | Not available: the Python Chronicle client cannot watch a read model. Observe the [MongoDB](mongodb.md#observe-a-collection) collection Chronicle projects into |
| OpenAPI | No OpenAPI or Swagger document. `/.cratis/commands` and `/.cratis/queries` describe the commands and queries with JSON schemas |
| MCP | Commands and queries cannot be exposed as MCP tools |
| Command operations | No counterpart of the `ICommandOperation` contract of Arc on .NET |
| Analyzers | No compile-time diagnostics. Duplicate routes and invalid declarations raise when the application is built, at startup |
| Telemetry | No metrics or traces of its own. Arc logs through the standard `logging` module, under the `cratis_arc` loggers. With OpenTelemetry installed, request spans carry the rehearsal attributes and audit events of [rehearsals](rehearsals.md#auditing) |
| Rehearsal data | The read model overlays of rehearsals and branches cover MongoDB through `Collection[T]`; a raw driver collection reads production. There is no SQL store, so no SQL overlay |
| Verified callers | [Signed forwarded identity v2](authorization-and-identity.md#signed-forwarded-identity-v2) turns a direct browser session into its persisted person, and gives a forwarded bearer to a verifier you supply. Arc for Python has no counterparts of the verified caller accessor, capability hosting or the personal access token and workload caller adapters of Arc on .NET, and, like Arc on .NET, no nonce store shared by replicas |
| Tenant selection confirmation | No endpoint for AuthProxy to confirm tenant selections, so the tenant selection audit actions are never recorded |

## Hosting

- Arc must be [mounted at the root](hosting.md#mount-into-another-application) of another ASGI application; under a path prefix every route answers `404`.
- A mounted Arc application does not get its lifespan from Starlette: forward it, or startup and shutdown callbacks, and so the Chronicle connection, never run.
- FastAPI has not been verified.
- [Client-certificate admission](authorization-and-identity.md#require-authproxys-client-certificate), and with it signed forwarded identity v2, needs an ASGI server that terminates TLS and reports the client certificate through the ASGI TLS extension. Uvicorn does not report it.
- In-memory state, such as an `ObservableSubject` or `InMemoryAvailability`, is per process; it is not shared between workers or replicas.

## Chronicle

- Events for different event sources in one command are separate appends, not one transaction: an earlier group stays appended when a later one is refused.
- Reactors, reducers and projections do not run against `FakeEventStores` in tests.

See [Chronicle](chronicle.md#limits).

## Pitfalls

These work as described, but are easy to get wrong:

- **`Result` responses in proxies.** A handler that returns `Result[T, ValidationResult]` works over HTTP, but the generated command has no response type: `T` is not generated.
- **Command policies see the raw body.** A policy runs before binding, so for a command it gets the request body as a `dict` with wire names, not the command. A policy that asks for a type nothing provides fails with `dependencyUnavailable`; for a namespace rule this includes every query in the namespace.
- **Malformed query arguments** answer with two validation results: `malformedRequest`, and the argument is required.
- **Module-level queries** take their full name from their module's namespace, not from the read model they return.
- **Identity details schema.** When the provider's return annotation is a union, such as `UserDetails | IdentityDetails`, pass `details=` to `@identity_details_provider`, or `/.cratis/identity-details/schema` and the proxy have no type.
- **`/.cratis/me` without a provider** answers `404`, not an anonymous identity.

## Known rough edges

- `cratis-arc build` prints the event model step's result as a Python object representation rather than a summary.
- With the availability extension, its built-in read model appears in the event model as an `Arc/Availability` slice, reported as a view that consumes no events.

## Related

- [Contributing](contributing.md) to help close a gap.
- The shared [Arc documentation](/arc/) for what Arc on .NET offers.
