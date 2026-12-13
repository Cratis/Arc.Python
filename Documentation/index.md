---
title: Arc for Python
description: Arc for Python turns Pydantic models into commands, queries and an HTTP API on ASGI that the Arc React packages, Cratis Components and Lens use unchanged.
---

Arc for Python is the [Arc](/arc/) CQRS framework for Python. You declare commands and read models as Pydantic models, and Arc serves them on ASGI (Starlette): bound, validated, authorized, tenant-aware and reachable from `@cratis/arc`, `@cratis/arc.react`, Cratis Components and the Lens browser extension.

## Without Arc, with Arc

Without a framework, every feature repeats the same plumbing. A route parses the body, a schema validates it, a dependency checks who is calling, the handler shapes an error response, a WebSocket endpoint pushes updates, and the TypeScript client that calls it all is written by hand and drifts.

With Arc, a feature is a command and a read model. Binding, validation, authorization, the result envelope, live updates and the typed TypeScript client are the framework's job.

```python
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from cratis_arc import Observable, ObservableSubject, command, concept, query, read_model


@concept
@dataclass(frozen=True)
class AuthorId:
    value: UUID


@read_model
class Author(BaseModel):
    """An author in the library."""

    id: AuthorId
    name: str

    @query
    def observe_all() -> Observable[list[Author]]:
        """Every registered author, pushed again on each change."""
        return AUTHORS


AUTHORS: ObservableSubject[list[Author]] = ObservableSubject([])


@command
class RegisterAuthor(BaseModel):
    """Registers a new author."""

    name: str = Field(min_length=2, max_length=50)

    def handle(self) -> AuthorId:
        author_id = AuthorId(uuid4())
        AUTHORS.next([*AUTHORS.value, Author(id=author_id, name=self.name)])
        return author_id
```

`POST /api/authors/register-author` now validates the name, runs the handler and answers with the Arc command result. `GET /api/authors/observe-all` answers with a snapshot, and streams every change over Server-Sent Events or WebSockets. `cratis-arc proxies` writes `RegisterAuthor.ts` and `ObserveAll.ts`, typed, with the `min_length` and `max_length` rules copied into a browser-side validator.

## What you get

- **Commands and queries as Pydantic models.** Fields, rules and authorization are declarations; `handle` is your logic. Nothing is parsed from source: Arc reads the declarations when the application starts.
- **The Arc HTTP contract on ASGI.** Routes, statuses, result envelopes, paging, sorting, the `QUERY` method and correlation follow the [Arc HTTP contract](/arc/http-contract/), so the existing frontend packages work unchanged.
- **Observable queries.** Return an `Observable` and Arc serves it as a snapshot, over Server-Sent Events, over a WebSocket, and through the multiplexed hubs with change sets.
- **Identity and tenancy.** `/.cratis/me` with typed identity details, roles and policies, forwarded identity headers and AuthProxy's signed forwarded identity (`v1`, `v3` and ES256 `v2`) with client-certificate admission, development users for Lens, and tenant resolvers.
- **Availability.** Audiences, blocks and suspension decide which parts of the application exist for the caller, with the same model as Arc on .NET.
- **Rehearsals.** Stages inside the production deployment that an authorized caller selects per request, with their own configuration, availability preset and an audit trail.
- **TypeScript proxies.** `cratis-arc proxies` generates typed commands and queries for React from your Python declarations.
- **Optional integrations.** Tenant-aware MongoDB with change-stream observable queries, and Chronicle, where commands append the events they return.
- **Testing in process.** `Scenario` runs commands and queries through the real pipelines without HTTP.

Arc for Python packages install from GitHub, not PyPI. [Limits and gaps](limits-and-gaps.md) lists what is not at parity with Arc on .NET.

## Packages

| Package | Import | Holds |
| --- | --- | --- |
| `cratis-arc` | `cratis_arc` | The core: commands, queries, validation, authorization, identity, tenancy, availability, event model, ASGI host, proxies and the `cratis-arc` CLI |
| `cratis-arc-mongodb` | `cratis_arc_mongodb` | Tenant-aware MongoDB collections and observable queries over change streams |
| `cratis-arc-chronicle` | `cratis_arc_chronicle` | Commands append events to Chronicle; Chronicle read models are injected |

## Where to go next

- New here? [Get started](get-started.md) builds an authors feature, runs it and calls it from React.
- Writing features? [Commands](commands.md), [queries](queries.md) and [observable queries](observable-queries.md).
- Building a React frontend? [Proxy generation and the CLI](proxy-generation.md).
- Storing data? [MongoDB](mongodb.md) or [Chronicle](chronicle.md).
- Contributing? [Contributing](contributing.md).

## Related

- The language-neutral [Arc HTTP contract](/arc/http-contract/) this implementation follows.
- The shared [Arc frontend documentation](/arc/frontend/) for the React packages.
