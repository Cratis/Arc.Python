# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding a note to the tenant's notes collection."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from cratis_arc import command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel, Field

from ..notes.watcher_note import WatcherNote


@command
class AddWatcherNote(BaseModel):
    """Add a note to the notes collection of the caller's tenant."""

    text: str = Field(min_length=1, max_length=500)

    async def handle(self, notes: Collection[WatcherNote]) -> UUID:
        note = WatcherNote(id=uuid4(), text=self.text, created_at=datetime.now(UTC))
        await notes.insert(note)
        return note.id
