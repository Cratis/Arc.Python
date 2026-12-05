# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Removing an item from the collection."""

from __future__ import annotations

from cratis_arc import command
from pydantic import BaseModel

from ..observable_collection_store import ObservableCollectionStore


@command
class RemoveObservableCollectionItem(BaseModel):
    """Remove an item from the collection."""

    id: int

    def handle(self, store: ObservableCollectionStore) -> None:
        store.remove(self.id)
