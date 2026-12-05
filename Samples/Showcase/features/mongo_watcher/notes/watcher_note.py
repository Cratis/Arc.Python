# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing the notes of the tenant's ``watcherNotes`` collection, live from MongoDB change streams."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from cratis_arc import Observable, query, read_model
from cratis_arc_mongodb import Collection, document
from pydantic import BaseModel


@read_model
@document(collection="watcherNotes")
class WatcherNote(BaseModel):
    """A note stored in the second collection of the watcher demo."""

    id: UUID
    text: str
    created_at: datetime

    @query
    async def observe_all(notes: Collection[WatcherNote]) -> Observable[list[WatcherNote]]:
        """Every note, again when a note changes."""
        return await notes.observe(sort="created_at")
