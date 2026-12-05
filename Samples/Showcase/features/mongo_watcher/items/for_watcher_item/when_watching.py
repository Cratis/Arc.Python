# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Watching the items, which also follows the notes: a live join of two collections."""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from cratis_arc_mongodb import MongoDB

from features.mongo_watcher.items.watcher_item import WatcherItem
from features.mongo_watcher.notes.watcher_note import WatcherNote

pytestmark = pytest.mark.mongodb

TIMEOUT = 10


async def test_watch_all_loads_the_items_again_when_a_note_is_added(mongodb: MongoDB) -> None:
    items, notes = mongodb.collection(WatcherItem), mongodb.collection(WatcherNote)
    await items.insert(WatcherItem(id=uuid4(), name="Anvil", created_at=datetime.now(UTC)))
    stream = WatcherItem.watch_all(items, notes).subscribe()
    first = await asyncio.wait_for(anext(stream), TIMEOUT)

    await notes.insert(WatcherNote(id=uuid4(), text="Remember the anvil", created_at=datetime.now(UTC)))
    again = await asyncio.wait_for(anext(stream), TIMEOUT)

    await stream.aclose()
    assert [item.name for item in first] == [item.name for item in again] == ["Anvil"]
