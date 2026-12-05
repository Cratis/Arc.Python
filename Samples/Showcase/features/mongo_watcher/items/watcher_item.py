# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing the items of the tenant's ``watcherItems`` collection, live from MongoDB change streams."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from cratis_arc import Observable, query, read_model
from cratis_arc_mongodb import Collection, MongoQuery, document
from pydantic import BaseModel

from ..notes.watcher_note import WatcherNote
from ..reload_on import reload_on


@read_model
@document(collection="watcherItems")
class WatcherItem(BaseModel):
    """An item stored in the ``watcherItems`` collection of the tenant's database."""

    id: UUID
    name: str
    created_at: datetime

    @query
    def watch_all(items: Collection[WatcherItem], notes: Collection[WatcherNote]) -> Observable[list[WatcherItem]]:
        """Every item, again when the items **or the notes** change."""
        return reload_on(lambda: items.find(sort="created_at"), items.observe(), notes.observe())

    @query
    async def observe_all(items: Collection[WatcherItem]) -> Observable[list[WatcherItem]]:
        """Every item, again only when an item changes."""
        return await items.observe(sort="created_at")

    @query
    def paged(items: Collection[WatcherItem]) -> MongoQuery[WatcherItem]:
        """The items as a page: paging and sorting happen in MongoDB."""
        return items.query(sort="created_at")
