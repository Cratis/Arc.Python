# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Removing an item."""

from __future__ import annotations

from cratis_arc import command
from pydantic import BaseModel

from ..change_stream_store import ChangeStreamStore


@command
class RemoveChangeStreamItem(BaseModel):
    """Remove an item."""

    id: int

    def handle(self, store: ChangeStreamStore) -> None:
        store.remove(self.id)
