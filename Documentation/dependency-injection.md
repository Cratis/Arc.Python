---
title: Services
description: Register services in Arc for Python as singletons, per-operation or transient, inject them by type annotation, and resolve your own types with resolvers.
---

Command handlers, `validate`, `provide`, validators, policies, queries and identity providers declare what they need as annotated parameters. Arc resolves each one by its type from `arc.services`, a small container keyed by type.

## Register a service

```python
import datetime as dt

from cratis_arc import Arc, ArcContext


class Clock:
    def now(self) -> dt.datetime:
        return dt.datetime.now(dt.UTC)


class UnitOfWork:
    def __init__(self, clock: Clock, context: ArcContext) -> None:
        self.started = clock.now()
        self.tenant = context.tenant_id


arc = Arc("Library", packages=["library"])
arc.services.add_singleton(Clock)
arc.services.add_scoped(UnitOfWork)
```

| Method | Lifetime |
| --- | --- |
| `add_singleton(Type)`, `add_singleton(Type, instance)`, `add_singleton(Type, factory=f)` | One instance for the application, created on first use |
| `add_scoped(Type)` or `add_scoped(Type, factory)` | One instance per command or query execution |
| `add_transient(Type)` or `add_transient(Type, factory)` | A new instance every time it is asked for |

A class or factory is called with its own parameters resolved the same way, so `UnitOfWork` above receives the `Clock` and the operation's `ArcContext`. A parameter with a default is left out when nothing provides it.

Constructor parameters are read from the annotations of `__init__`. In a module with `from __future__ import annotations`, Arc cannot read them yet; register a factory function instead, whose annotations it can read:

```python
def unit_of_work(clock: Clock, context: ArcContext) -> UnitOfWork:
    return UnitOfWork(clock, context)


arc.services.add_scoped(UnitOfWork, unit_of_work)
```

## Ask for a service

```python
@query
def current(clock: Clock, work: UnitOfWork) -> Now: ...
```

Always available, without registration: `ArcContext`, `Principal`, `QueryContext`, `Services` and `Arc`. In a command, what `provide` returned is offered by type too. A parameter nothing provides, and that has no default, fails the operation with a validation result of reason `dependencyUnavailable`; the log says which type was missing.

## Resolvers

A resolver resolves types the container does not hold, such as generic types or values that depend on the tenant. It returns `Services.NOT_RESOLVED` for anything it does not own. This is how [MongoDB](mongodb.md) provides `Collection[Author]` and [Chronicle](chronicle.md) the event log.

```python
from cratis_arc import ArcContext, Services
from cratis_arc.services import Deferred


def settings_resolver(annotation, context: ArcContext):
    if annotation is Settings:

        async def load() -> Settings:
            return await settings_store.for_tenant(context.tenant_id)

        return Deferred(load)
    return Services.NOT_RESOLVED


arc.services.add_resolver(settings_resolver)
```

Return the value directly, or a `Deferred` when it must be loaded asynchronously; Arc awaits it before calling the function that asked. Resolvers are consulted in order, after the registrations.

## Outside an operation

`arc.context()` creates a context for jobs and startup code, and `context.resolve(Type)` resolves a service for it. `current_context()` returns the context of the operation running on the current task, or `None`.

## Related

- [Commands](commands.md#ask-for-what-you-need) and [queries](queries.md#arguments-and-services).
- [Hosting](hosting.md) for startup and shutdown callbacks.
