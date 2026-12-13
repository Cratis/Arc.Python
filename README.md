# Arc for Python

Arc for Python is an opinionated CQRS application framework for ASGI, with model-bound commands and queries,
validation, authorization, observable queries, multi-tenancy, availability, an event model, and TypeScript proxies for
React. It runs on [Starlette](https://www.starlette.io) with [Pydantic](https://docs.pydantic.dev) models, stores read
models in MongoDB, and records events in [Cratis Chronicle](https://github.com/Cratis/Chronicle).

[![Build](https://github.com/Cratis/Arc.Python/actions/workflows/build.yml/badge.svg)](https://github.com/Cratis/Arc.Python/actions/workflows/build.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Discord](https://img.shields.io/discord/1182595891576717413?label=Discord&logo=discord&color=7289da)](https://discord.gg/kt4AMpV8WV)

> The packages are built and tested here and install from GitHub; they are not on PyPI yet. [Limits and gaps](Documentation/limits-and-gaps.md) lists what is not at parity with Arc on .NET.

## Overview

You write a command as a Pydantic model with a `handle` method, and a query as a function. Arc binds, validates,
authorizes and runs them, and serves them over the [Arc HTTP contract](https://github.com/Cratis/Arc/blob/main/Documentation/http-contract.md),
so `@cratis/arc`, `@cratis/arc.react`, Cratis Components and [Lens](https://github.com/Cratis/Lens) work unchanged.

```python
from dataclasses import dataclass
from uuid import UUID, uuid4

from cratis_arc import ValidationResult, command, concept, query, read_model
from pydantic import BaseModel, Field


@concept
@dataclass(frozen=True)
class AuthorId:
    value: UUID


AUTHORS: dict[AuthorId, str] = {}


@command
class RegisterAuthor(BaseModel):
    """Registers a new author."""

    name: str = Field(min_length=2, max_length=50)

    def validate(self) -> ValidationResult | None:
        if self.name in AUTHORS.values():
            return ValidationResult.error("An author with that name exists", members=["name"])
        return None

    def handle(self) -> AuthorId:
        author_id = AuthorId(uuid4())
        AUTHORS[author_id] = self.name
        return author_id


@read_model
class Author(BaseModel):
    id: AuthorId
    name: str

    @query
    def all_authors() -> list["Author"]:
        return [Author(id=key, name=name) for key, name in AUTHORS.items()]
```

```python
# app.py
from cratis_arc import Arc

arc = Arc("Library", packages=["library"])
app = arc.asgi()
```

```text
$ cratis-arc routes --app app:arc
POST        /api/authors/registration/register-author           Library.Authors.Registration.RegisterAuthor
POST        /api/authors/registration/register-author/validate  Library.Authors.Registration.RegisterAuthor
GET, QUERY  /api/authors/listing/all-authors                    Library.Authors.Listing.Author.AllAuthors
```

## What you get

- **Model-bound commands and queries.** Routes, namespaces and names come from the module path, so a feature folder is a
  vertical slice. `provide` supplies state to `handle`, `validate` and `@validator` add rules, and
  `Result[Event, ValidationResult]` rejects with a reason.
- **The exact Arc contract.** `CommandResult` and `QueryResult` match field for field, including statuses, correlation
  ids, validation reasons, severities, paging, sorting and the RFC `QUERY` method.
- **Observable queries.** Return an `Observable` or an async generator, and it is served as an HTTP snapshot, direct
  SSE, direct WebSocket and through the multiplexed WebSocket and SSE hubs, with subscription revisions and full or
  delta transfer modes. Query health is available at `/.cratis/queries/health`.
- **Multi-tenancy.** The tenant is resolved from a header, query string, claim, subdomain or your own function. It
  selects the Chronicle namespace and the MongoDB database (`library+acme`).
- **Identity and authorization.** Use `@roles`, `@authorize`, `@allow_anonymous`, namespace-wide authorization,
  forwarded identity (`x-ms-client-principal`) and AuthProxy's signed forwarded identity (HMAC `v1`/`v3` and ES256
  `v2`, with client-certificate admission of the forwarding hop), typed identity details at `/.cratis/me`, and
  development users and tenants for Lens.
- **Availability.** Audiences, blocks, scopes, gates and suspension are decided by the same engine as Arc on .NET and
  pass its shared conformance vectors. The result is served live at `/.cratis/availability`.
- **Event model.** `cratis-arc build` writes `.cratis/event_model` (catalog, board models and Screenplay), and
  `/.cratis/event-model/` serves the event model explorer.
- **TypeScript proxies.** `cratis-arc proxies` generates typed commands and queries, with client-side validation and
  React hooks. The output is deterministic, compiles under strict TypeScript, and is exercised against the published
  `@cratis/arc` packages in CI.
- **MongoDB.** `cratis-arc-mongodb` provides tenant-aware collections with the .NET storage conventions, database-side
  paging and sorting, and change-stream observable queries.
- **Chronicle.** With `cratis-arc-chronicle`, returned events are appended with the caller's identity and correlation.
  Constraint and concurrency violations come back as validation results, and read models are injected into `handle`.
- **Testing.** `cratis_arc.testing.Scenario` runs the real pipelines in process. `cratis_arc_chronicle.testing` adds an
  in-memory event store with constraint and concurrency checks.

Arc for Python is part of the Cratis family of Arc implementations for [.NET](https://github.com/Cratis/Arc),
[Kotlin and Java](https://github.com/Cratis/Arc.Kotlin), [Go](https://github.com/Cratis/Arc.Go),
[TypeScript](https://github.com/Cratis/Arc.TypeScript) and [Elixir](https://github.com/Cratis/Arc.Elixir).

## Install from GitHub

The packages are installed straight from this repository until they are published to PyPI. Python 3.11 or later is
required.

| Package | Install with pip |
| --- | --- |
| `cratis-arc` (core, ASGI host, proxies, CLI) | `pip install "cratis-arc[server] @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc"` |
| `cratis-arc-mongodb` | `pip install "cratis-arc-mongodb @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc_mongodb"` |
| `cratis-arc-chronicle` | `pip install "cratis-arc-chronicle @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc_chronicle"` |

The `server` extra adds [uvicorn](https://www.uvicorn.org) for `cratis-arc serve`. The integration packages depend on
`cratis-arc`, which is not on PyPI either, so install `cratis-arc` first, or together with them in one command:

```bash
pip install \
  "cratis-arc[server] @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc" \
  "cratis-arc-mongodb @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc_mongodb"
```

To pin a version, add a tag or commit to the URL: `git+https://github.com/Cratis/Arc.Python@<commit>#subdirectory=Source/arc`.

With [uv](https://docs.astral.sh/uv/), the same packages can go in your `pyproject.toml`:

```toml
[project]
dependencies = ["cratis-arc[server]", "cratis-arc-mongodb", "cratis-arc-chronicle"]

[tool.uv.sources]
cratis-arc = { git = "https://github.com/Cratis/Arc.Python", subdirectory = "Source/arc" }
cratis-arc-mongodb = { git = "https://github.com/Cratis/Arc.Python", subdirectory = "Source/arc_mongodb" }
cratis-arc-chronicle = { git = "https://github.com/Cratis/Arc.Python", subdirectory = "Source/arc_chronicle" }
```

`cratis-arc-chronicle` installs [Chronicle for Python](https://github.com/Cratis/Chronicle.Python) from GitHub as well,
so it needs git and network access to GitHub.

## Run it

```bash
cratis-arc serve --app app:arc --reload        # or: uvicorn app:app --reload
cratis-arc proxies --app app:arc --output web/src/api
```

`[tool.cratis-arc]` in your `pyproject.toml` stores the defaults, so `cratis-arc proxies` and `cratis-arc build` need
no arguments:

```toml
[tool.cratis-arc]
app = "app:arc"
proxies = "web/src/api"
```

Set `CRATIS_ENVIRONMENT=Development` to turn on the discovery routes for Lens and the event model explorer without
authentication, along with development identity, and rehearsals and availability overrides sent by tools as headers.

## Documentation

- [Get started](Documentation/get-started.md)
- [Commands](Documentation/commands.md) and [queries](Documentation/queries.md)
- [Proxy generation and the CLI](Documentation/proxy-generation.md)
- [Tenancy](Documentation/tenancy.md), [MongoDB](Documentation/mongodb.md) and [Chronicle](Documentation/chronicle.md)
- [Availability](Documentation/availability.md) and the [event model](Documentation/event-model.md)
- [Testing](Documentation/testing.md)
- [Limits and gaps](Documentation/limits-and-gaps.md)

The same pages are published on [cratis.io](https://www.cratis.io) under Arc, Backend, Python, and the shared Arc pages
there carry a Python tab.

## Samples

[`Samples/`](Samples) holds runnable applications with React frontends: `Tasks` (the smallest app), `Library`
(Chronicle, availability and roles) and `Showcase` (the showcase from Arc on .NET: live feeds, both hubs, delta mode,
MongoDB with tenancy). Each has a `run.sh`.

## Repository layout

| Path | Holds |
| --- | --- |
| [`Source/arc`](Source/arc) | `cratis-arc`: core, ASGI host, hubs, identity, tenancy, availability, event model, proxies, CLI |
| [`Source/arc_mongodb`](Source/arc_mongodb) | `cratis-arc-mongodb`: tenant-aware MongoDB and change-stream observable queries |
| [`Source/arc_chronicle`](Source/arc_chronicle) | `cratis-arc-chronicle`: commands append events to Chronicle |
| [`Source/event_model_viewer`](Source/event_model_viewer) | The event model explorer's sources; its build ships inside `cratis-arc` |
| [`ContractTests`](ContractTests) | Generated proxies compiled and run against the published `@cratis/arc` packages |
| [`Samples`](Samples) | Runnable samples |
| [`Documentation`](Documentation) | Usage documentation and the Python snippets of the shared Arc docs |

## Contributing

```bash
uv sync                                   # installs the three packages and the development tools into .venv
uv run ruff check . && uv run ruff format --check .
uv run mypy Source/arc/src Source/arc_mongodb/src Source/arc_chronicle/src
uv run pytest                             # MongoDB and Chronicle tests run when MONGODB_URL / CHRONICLE_CONNECTION_STRING are set
ContractTests/run.sh                      # proxy contract (Node.js 22)
```

`Source/arc_mongodb/scripts/start-mongo.sh` starts a local replica set without Docker. Pull requests run the same checks
in [`.github/workflows/build.yml`](.github/workflows/build.yml). See [contributing](Documentation/contributing.md).

## License

[MIT](LICENSE)
