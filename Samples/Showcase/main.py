# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The Showcase application: the showcase pages of Arc on .NET and Arc.Elixir, as vertical slices.

* In-memory stores (singleton services holding ``ObservableSubject``\\ s) back the live feed, the observable
  collections and the change stream; two clocks tick the ticker and the query showcase while the host runs.
* The cross-cutting authorization feature declares no roles: the namespace rule below guards all of it.
* The MongoDB feature keeps a database per tenant (``arc_showcase``, ``arc_showcase+acme``, ...) and pushes its lists
  from change streams. ``MONGODB_URL`` names a replica set (``mongodb://localhost:27017/?directConnection=true``).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from cratis_arc import DEFAULT_TENANT, Arc, ArcOptions, DevelopmentTenant, DevelopmentUser
from cratis_arc_mongodb import MongoDB

from cookie_identity import CookieIdentity
from features.change_stream.change_stream_store import ChangeStreamStore
from features.live_feed.live_feed_store import LiveFeedStore
from features.observable_collection.observable_collection_store import ObservableCollectionStore
from features.observable_collection_with_guid.observable_collection_with_guid_store import (
    ObservableCollectionWithGuidStore,
)
from features.query_showcase.showcase_clock import ShowcaseClock
from features.ticker.observing.ticker import TickerClock
from spa import serve_web_app

DATABASE = "arc_showcase"
MONGODB_URL = os.environ.get("MONGODB_URL", "mongodb://localhost:27017/?directConnection=true")
SECURED_ROLE = "CrossCuttingAuthorization"

# Who and where the development tools (the web app's toolbar, Lens) can sign in. Demonstration only.
USERS = [
    DevelopmentUser("demo-user", "Demo User", roles=["User"]),
    DevelopmentUser("secure-user", "Secure User", roles=["User", SECURED_ROLE]),
]
TENANTS = [
    DevelopmentTenant(DEFAULT_TENANT, "Default"),
    DevelopmentTenant("acme", "ACME"),
    DevelopmentTenant("globex", "Globex"),
]


def create_app(*, mongodb: MongoDB | None = None, run_clocks: bool = True) -> Arc:
    """A new Showcase application with empty stores. Tests pass their own MongoDB and leave the clocks still."""
    options = ArcOptions(environment=os.environ.get("CRATIS_ENVIRONMENT", "Development"))
    arc = Arc("Showcase", packages=["features"], options=options)
    for store in (LiveFeedStore, ObservableCollectionStore, ObservableCollectionWithGuidStore, ChangeStreamStore):
        arc.services.add_singleton(store, store())
    ticker, showcase = TickerClock(), ShowcaseClock()
    arc.services.add_singleton(TickerClock, ticker)
    arc.services.add_singleton(ShowcaseClock, showcase)
    if run_clocks:
        _run_while_hosted(arc, ticker.run, showcase.run)
    arc.authorize_namespace("Features.CrossCuttingAuthorization", roles=[SECURED_ROLE])
    arc.use(mongodb or MongoDB(url=MONGODB_URL, database=DATABASE))
    arc.development_users(USERS)
    arc.development_tenants(TENANTS)
    serve_web_app(arc, Path(__file__).resolve().parent / "web" / "dist")
    return arc


def _run_while_hosted(arc: Arc, *loops: Callable[[], Coroutine[Any, Any, None]]) -> None:
    """Start ``loops`` (async callables) when the host starts and cancel them when it stops."""
    tasks: list[asyncio.Task[None]] = []

    def start() -> None:
        tasks.extend(asyncio.create_task(loop()) for loop in loops)

    async def stop() -> None:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        tasks.clear()

    arc.on_startup(start)
    arc.on_shutdown(stop)


arc = create_app()
app = CookieIdentity(arc.asgi())
