<!-- Copyright (c) Cratis. All rights reserved. Licensed under the MIT license. See LICENSE file in the project root for full license information. -->
# Samples

Runnable samples of Arc for Python. Each sample has a `run.sh`: `./run.sh` starts it, `./run.sh test` tests it and `./run.sh proxies` regenerates its TypeScript proxies. `./run-tests.sh` here tests all of them, and `python check_slices.py` proves they keep the vertical-slice layout.

Requirements: Python 3.11+ with `cratis-arc[server]`, `cratis-arc-mongodb` and `cratis-arc-chronicle` installed, plus `pytest`, `pytest-asyncio` and `httpx` for the specifications. The scripts use `$PYTHON`, else the repository `.venv`, else `python3`. Node.js 22+ and npm build the web apps from their lockfiles. Docker is needed to run `Library` (Chronicle) and the MongoDB page of `Showcase`; the specifications of all three run without it, and skip the ones that need a database.

| Sample | What it shows | Start | Port |
| --- | --- | --- | --- |
| [`Tasks`](Tasks) | The smallest Arc app: a model-bound command with a validator, snapshot and observable queries, paging and sorting, a concept argument; no database, no Docker | `./run.sh` | 8001 |
| [`Library`](Library) | An event-sourced app on Chronicle: commands appending events, a unique constraint, projections and a reducer, role authorization, a Plus audience gating borrowing (availability), live lists, a React app on Cratis Components (experimental Chronicle integration) | `./run.sh` or `./run.sh dev` | 8000 / 5173 |
| [`Showcase`](Showcase) | The .NET and Elixir showcases ported: ticker, live feed, query showcase, conditional queries, authentication and identity details, cross-cutting authorization, observable collections (int and Guid ids), change stream, MongoDB with tenancy; WebSocket and SSE hubs, delta transfer mode | `./run.sh` or `./run.sh dev` | 8002 / 5174 |

In Development every sample serves the `/.cratis` discovery endpoints (`commands`, `queries`, `structure`, `users`, `tenants`, `me`, the identity details schema and the `event-model` explorer) with development users and tenants, so [Lens](https://github.com/Cratis/Lens) can sign in as them.

## Every sample is a set of vertical slices

Each feature is a package under `features/`, and each slice in it holds everything for one behavior: the Python artifacts, the TypeScript proxies generated beside them, the UI that uses them and the `for_<subject>/when_<context>.py` specifications.

```text
features/live_feed/
├── live_feed_store.py              shared by the slices of the feature
├── LiveFeedPage.tsx                the page, composing the slices
├── posting/
│   ├── post_to_feed.py             the PostToFeed command and its response
│   ├── PostToFeed.ts, index.ts     generated proxies
│   └── for_post_to_feed/
│       └── when_posting.py         specifications, with cratis_arc.testing.Scenario
└── viewing/
    ├── live_feed.py                the LiveFeed read model and its queries
    ├── All.ts, ByAuthor.ts, ...    generated proxies
    └── for_live_feed/when_observing.py
```

There are no `controllers/`, `services/` or `components/` folders. The `for_*` folders are not packages, so the application never imports its specifications. `python check_slices.py` fails when a layer folder appears, a generated proxy leaves `features/`, or a slice has no specifications; `./run.sh test` also fails when a committed proxy is stale.

## Chronicle for `Library`

`./run.sh` starts `cratis/chronicle:latest-development` with `docker compose -f Samples/Library/docker-compose.yml up -d`. Set `CHRONICLE_URL` and `CHRONICLE_MONGODB_URL` to use a kernel you run yourself.

## MongoDB for `Showcase`

`./run.sh` starts a one-node MongoDB replica set with `docker compose -f Samples/Showcase/docker-compose.yml up -d` (change streams need a replica set). Set `MONGODB_URL` to use your own, or `MONGODB_PORT` to move the container. To run the MongoDB specifications of `Showcase` and `Library` too, point `MONGODB_URL` at a replica set (for example `mongodb://127.0.0.1:27017/?directConnection=true`).

## Which .NET, Elixir and TypeScript samples map to what

| Arc (.NET), Arc.Elixir and Arc.TypeScript | Arc for Python |
| --- | --- |
| .NET `ArcCore` and `Core`, Elixir `plug`, TypeScript `Tasks` | `Tasks` |
| .NET `Chronicle`, Elixir `phoenix` and `frontend`, TypeScript `Library` | `Library` |
| .NET `AspNetCore` and `Shared`, Elixir `showcase`, TypeScript `Showcase` | `Showcase` |
| .NET `Layered`, `Layered.Contracts`, `Maui`, `SqlDependencyTest` | Not ported, see the [`Showcase` README](Showcase/README.md) |
