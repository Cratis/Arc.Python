<!-- Copyright (c) Cratis. All rights reserved. Licensed under the MIT license. See LICENSE file in the project root for full license information. -->
# Showcase: the Arc samples as vertical slices

The showcase pages of [Arc.Elixir](https://github.com/Cratis/Arc.Elixir/tree/main/Samples/showcase), [Arc for TypeScript](https://github.com/Cratis/Arc.TypeScript/tree/main/Samples/Showcase) and the shared [Arc (.NET) samples](https://github.com/Cratis/Arc/tree/main/Samples), ported to Arc for Python: an ASGI backend, generated TypeScript proxies and a small React shell. It is a development demonstration, not an authentication template: the users are synthetic and chosen in the toolbar.

## Run it

From the repository root (Python 3.11+ with `cratis-arc[server]` and `cratis-arc-mongodb`, Node.js 22+, and Docker for the MongoDB page):

```sh
Samples/Showcase/run.sh          # starts MongoDB, builds the web app, serves everything on http://127.0.0.1:8002
Samples/Showcase/run.sh dev      # MongoDB, the backend with reload on :8002 and Vite on http://127.0.0.1:5174
Samples/Showcase/run.sh test     # slice layout, proxies, specifications and the web build
Samples/Showcase/run.sh proxies  # regenerates the TypeScript proxies
```

Stop MongoDB again with `docker compose -f Samples/Showcase/docker-compose.yml down`. `PORT` moves the backend, `MONGODB_URL` selects another MongoDB replica set (then Docker is not used), `MONGODB_PORT` moves the compose container. Without MongoDB every page works except the MongoDB one. The MongoDB specifications run when `MONGODB_URL` answers and are skipped otherwise.

The toolbar switches the transport (WebSocket or Server-Sent Events), the number of connections, direct mode, the transfer mode (full or delta), the tenant (Default, ACME, Globex) and the signed-in user (anonymous, Demo User, Secure User). Changing one reloads the page, so every subscription opens again with it. The user and tenant travel as headers on HTTP requests and as cookies on WebSocket and EventSource connections, which `cookie_identity.py` turns back into the headers Arc reads.

## Features

| Feature | Slices | What it shows |
| --- | --- | --- |
| `ticker` | `observing` | An observable query over a counter a background task ticks every second |
| `live_feed` | `posting`, `viewing` | A validated command with a response, and two live queries, one with an argument |
| `query_showcase` | `querying` | The four kinds of query (observable or not, one item or many), Arc paging and sorting, and the conditional-queries page (`when(condition)`) |
| `authentication` | `streams` | A read model that requires `@authorize()` with one `@allow_anonymous` query; an `Observable` subclass with an HTTP snapshot |
| `identity` | | The identity details provider behind `/.cratis/me`, given the tenant of the request |
| `cross_cutting_authorization` | `securing` | `arc.authorize_namespace(...)` in `main.py` guards a command and a query that declare no roles |
| `observable_collection` | `adding`, `removing`, `listing` | A live list with numeric ids |
| `observable_collection_with_guid` | `adding`, `removing`, `listing` | The same with Guid ids |
| `change_stream` | `adding`, `updating`, `removing`, `listing` | Items matched by `identity_key="id"`: with delta transfer the hubs send added, replaced and removed items (`useChangeStream`) |
| `mongo_watcher` | `adding_items`, `adding_notes`, `items`, `notes` | `cratis-arc-mongodb`: a database per tenant (`arc_showcase`, `arc_showcase+acme`, ...), change-stream driven lists, paging in MongoDB, and a live join that reloads the items when the notes change |

## Follow the code

```text
features/change_stream/
├── change_stream_store.py           the in-memory items, shared by the slices
├── ChangeStreamPage.tsx             the page
├── adding/, updating/, removing/    a command each, its generated proxy and its specifications
└── listing/                         ChangeStreamItem and its observable query, proxies and specifications
web/                                 the shell: toolbar, navigation, Vite entry
main.py                              stores, clocks, the namespace rule, MongoDB, development users and tenants
cookie_identity.py, spa.py           cookie-to-header identity, serving web/dist
```

The pages are ports of the Arc.Elixir showcase pages, importing the proxies generated from the Python slices.

## Not ported

| Sample | Why |
| --- | --- |
| .NET `AspNetCore` controller-based commands and queries | Arc for Python has model-bound commands and queries only |
| .NET `Maui` | A .NET MAUI client; there is no Python equivalent |
| .NET `Layered` and `Layered.Contracts` | They exercise the .NET proxy generator across assemblies; the Python generator works on one application |
| .NET `SqlDependencyTest` | SQL Server notifications; Arc for Python has no SQL integration |
| .NET `Chronicle` showcase pages | Covered by the [`Library`](../Library) sample |

## Not verified here

The React shell is type-checked and built, and the backend was exercised over HTTP, Server-Sent Events, both hubs (including delta change sets and the MongoDB live join per tenant), but the shell was not opened in a browser and has no automated browser specifications.
