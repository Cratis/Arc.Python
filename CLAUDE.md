# Arc.Python — project context

Cratis Arc for Python: the Arc CQRS framework (commands, queries, validation, authorization, observable
queries, identity, tenancy, availability, event model, TypeScript proxy generation) on ASGI (Starlette) with
Pydantic models. It follows the language-neutral Arc HTTP contract of Arc on .NET
(`Cratis/Arc`, `Documentation/http-contract.md`) so `@cratis/arc`, `@cratis/arc.react`, Cratis Components
and Lens work unchanged. A framework repository, not an application.

## Layout

| Path | Holds |
| --- | --- |
| `Source/arc` | `cratis-arc` (`cratis_arc`): core, ASGI host, hubs, identity, tenancy, availability, event model, proxies, CLI |
| `Source/arc_mongodb` | `cratis-arc-mongodb` (`cratis_arc_mongodb`): tenant-aware MongoDB, change-stream observable queries |
| `Source/arc_chronicle` | `cratis-arc-chronicle` (`cratis_arc_chronicle`): commands append events to Chronicle via `cratis-chronicle` |
| `Samples/` | Runnable samples with React frontends on generated proxies |
| `ContractTests/` | Generated proxies compiled against the published `@cratis/arc` packages |
| `Documentation/` | Usage documentation and `client-snippets/` for the shared Arc docs |

## Conventions

- Python 3.11+, `ruff` (line length 120), `mypy`, `pytest` with `pytest-asyncio` (auto mode).
- Every source file starts with the Cratis copyright header.
- Wire format is camelCase JSON; Python is snake_case. Namespaces are the module path in PascalCase
  (`cratis_arc.naming.namespace_segments`); routes skip `segments_to_skip` leading segments.
- Integrations plug in through `Arc.use(extension)`: services/resolvers (`arc.services`), response value
  handlers, availability gates, extra routes (`arc.add_route`).
- Keep scratch work in the ignored `.ai-work/`. Integrate with merge commits; never force-push.

## Commands

```bash
uv sync                      # or: python -m venv .venv && pip install -e Source/arc -e Source/arc_mongodb ...
ruff check . && ruff format --check .
mypy Source/arc/src
pytest
```
