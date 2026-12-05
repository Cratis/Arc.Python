# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding an item to the tenant's watcher collection."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from cratis_arc import command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel, Field

from ..items.watcher_item import WatcherItem


@command
class AddWatcherItem(BaseModel):
    """Add an item to the watcher collection of the caller's tenant."""

    name: str = Field(min_length=1, max_length=100)

    async def handle(self, items: Collection[WatcherItem]) -> UUID:
        item = WatcherItem(id=uuid4(), name=self.name, created_at=datetime.now(UTC))
        await items.insert(item)
        return item.id
