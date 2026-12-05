---
title: Contributing
description: Set up the Arc for Python repository, run its linters, type checks, tests and proxy contract gate the way CI does, and send a change for review.
---

Arc for Python is developed in [Cratis/Arc.Python](https://github.com/Cratis/Arc.Python) under the MIT license. It follows the language-neutral HTTP contract of [Arc on .NET](https://github.com/Cratis/Arc); a change to what goes over the wire starts with that contract, not with this repository.

## Layout

| Path | Holds |
| --- | --- |
| `Source/arc` | `cratis-arc` (`cratis_arc`): core, ASGI host, hubs, identity, tenancy, availability, event model, proxies, CLI |
| `Source/arc_mongodb` | `cratis-arc-mongodb` (`cratis_arc_mongodb`) |
| `Source/arc_chronicle` | `cratis-arc-chronicle` (`cratis_arc_chronicle`) |
| `Source/event_model_viewer` | The event model explorer, a Node project built into `cratis_arc/event_model/explorer` |
| `Samples/` | The runnable [samples](samples.md) |
| `ContractTests/` | The proxy contract gate |
| `Documentation/` | This documentation, and the Python snippets of the shared Arc documentation in `client-snippets/` |

Each package has its own `pyproject.toml` and tests; the root `pyproject.toml` is a uv workspace with the development tools.

## Set up

With [uv](https://docs.astral.sh/uv/):

```bash
uv sync
```

Or with pip, Python 3.11 or later:

```bash
python -m venv .venv && . .venv/bin/activate
pip install --group dev
pip install -e "Source/arc[server]" -e Source/arc_mongodb -e Source/arc_chronicle
```

## Check a change

These are the checks CI runs on Python 3.11 to 3.14:

```bash
ruff format --check .
ruff check .
mypy Source/arc/src Source/arc_mongodb/src Source/arc_chronicle/src
pytest
```

Tests use pytest with `pytest-asyncio` in auto mode. Tests marked `mongodb` need a MongoDB replica set at `MONGODB_URL`, and tests marked `chronicle` a Chronicle development kernel at `CHRONICLE_CONNECTION_STRING`; without them they are skipped. For MongoDB, a single `mongod --replSet rs0` after `rs.initiate()` is enough. For Chronicle, run the `cratis/chronicle` development image:

```bash
MONGODB_URL="mongodb://localhost:27017/?replicaSet=rs0&directConnection=true" pytest Source/arc_mongodb/tests
CHRONICLE_CONNECTION_STRING=chronicle://localhost:35000 pytest Source/arc_chronicle/tests
```

### Proxy contract

A change to proxy generation must pass the contract gate, which needs Node.js 22 and npm:

```bash
ContractTests/run.sh
```

It generates the proxies of a fixture application twice and checks they are byte-identical, compiles them with strict TypeScript against the published `@cratis/arc`, `@cratis/arc.react` and `@cratis/fundamentals`, and runs the published client against the fixture application served by uvicorn.

### Event model explorer

The explorer's build output is committed, so installing from Git needs no Node.js. After changing `Source/event_model_viewer`, rebuild and commit the output:

```bash
cd Source/event_model_viewer && npm ci && npm run typecheck && npm run build
```

### Documentation

`python Documentation/verify-snippets.py` checks that every Python block in this documentation parses. The snippets of the shared Arc documentation are checked with `python Documentation/validate-client-snippets.py --strict`.

## CI

`build.yml` runs on every pull request:

| Job | Runs |
| --- | --- |
| Python 3.11 to 3.14 | Formatting, lint, type check, tests, and the package builds with the explorer inside the `cratis-arc` wheel |
| MongoDB package | The MongoDB tests against a replica set and a standalone server |
| Chronicle package | The Chronicle tests against a pinned development kernel |
| Proxy contract | `ContractTests/run.sh` |
| Event model explorer | Typecheck and build, and checks the committed output matches |
| Samples | The samples' tests |
| Documentation snippets | The shared documentation snippets |

## Conventions

- Every source file starts with the Cratis copyright header.
- `ruff` with a line length of 120, `mypy`, and American English in names, messages and documentation.
- The wire format is camelCase JSON; Python is snake_case.
- Integrations plug in through `arc.use(extension)`: services and resolvers, response value handlers, availability gates and routes. The core does not depend on them.

## Send a change

Open a pull request against `main` with one release label: `major`, `minor`, `patch`, or `no-release` for changes nothing ships, such as documentation. Pull requests are merged with a merge commit; history is never rewritten.

Report bugs and gaps as GitHub issues. The [limits and gaps](limits-and-gaps.md) page lists the known ones.
