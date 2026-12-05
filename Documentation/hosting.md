---
title: Hosting
description: Run an Arc for Python application with uvicorn or cratis-arc serve, mount it into a Starlette application, and run startup and shutdown work in its lifespan.
---

`arc.asgi()` returns a Starlette application that serves the whole [Arc HTTP contract](/arc/http-contract/): commands, queries, the observable query hubs and the `/.cratis` routes. Any ASGI server runs it; Arc for Python is developed and tested with uvicorn.

## Run it

```python
# library/app.py
from cratis_arc import Arc

arc = Arc("Library", packages=["library"])
app = arc.asgi()
```

```bash
uvicorn library.app:app --reload
```

Or let the CLI start uvicorn, which needs the `server` extra (`pip install "cratis-arc[server]"`):

```bash
cratis-arc serve --app library.app:arc --reload
```

`--app` names the `Arc` object, or a function returning one, not the ASGI application. Without it, `app` in `[tool.cratis-arc]` is used. `--host` defaults to `127.0.0.1` and `--port` to `8000`; `--reload` restarts when files below the working folder change.

Set `CRATIS_ENVIRONMENT=Development` on a development machine for exception detail, anonymous discovery and the development tools; see [Configuration](configuration.md#environment).

## Startup and shutdown

Callbacks registered with `on_startup` and `on_shutdown` run in the ASGI lifespan, sync or async. Extensions use them too: Chronicle connects to the kernel on startup, and MongoDB closes its clients on shutdown.

```python
async def warm_up() -> None:
    await catalog.load()


arc.on_startup(warm_up)
arc.on_shutdown(catalog.close)
```

A failing startup callback fails the server's startup.

## Mount into another application

Mount the Arc application at the root of a Starlette application, beside your own routes. Starlette does not run the lifespan of a mounted application, so forward it, or the startup and shutdown callbacks never run:

```python
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route

from library.app import arc

arc_app = arc.asgi()


@asynccontextmanager
async def lifespan(app: Starlette):
    async with arc_app.router.lifespan_context(arc_app):
        yield


async def ping(request):
    return PlainTextResponse("pong")


app = Starlette(routes=[Route("/ping", ping), Mount("/", app=arc_app)], lifespan=lifespan)
```

Put your own routes before the mount: the mount at `/` answers everything that reaches it.

Arc must be mounted at the root. Under a prefix (`Mount("/backend", ...)`) its routes do not match and every request answers `404`; give Arc a different route prefix with `ArcOptions.route_prefix` instead.

FastAPI is built on Starlette, so the same mount should work there, but it has not been verified.

## Behind a proxy and on several workers

- The tenant can come from the host (`"subdomain"` resolver); run uvicorn with `--proxy-headers` and `--forwarded-allow-ips` behind a proxy that rewrites it.
- [Forwarded identity headers](authorization-and-identity.md#forwarded-identity-headers) are trusted outside Development only when you say so; do it only behind ingress that strips them from client requests.
- State held in memory, such as an `ObservableSubject` or `InMemoryAvailability`, is per process. With several workers or replicas, observe a store that tells every process about changes, such as a [MongoDB](mongodb.md#observe-a-collection) collection.
- The observable query hubs hold one WebSocket or SSE connection per browser tab; size the server's connection limits for them.

## Related

- [Proxy generation](proxy-generation.md) for `cratis-arc` and its other commands.
- [Configuration](configuration.md) for every option and limit.
- [Limits and gaps](limits-and-gaps.md).
