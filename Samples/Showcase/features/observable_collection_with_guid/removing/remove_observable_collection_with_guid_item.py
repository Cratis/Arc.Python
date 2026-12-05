# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Removing an item from the collection."""

from __future__ import annotations

from uuid import UUID

from cratis_arc import command
from pydantic import BaseModel

from ..observable_collection_with_guid_store import ObservableCollectionWithGuidStore


@command
class RemoveObservableCollectionWithGuidItem(BaseModel):
    """Remove an item from the collection."""

    id: UUID

    def handle(self, store: ObservableCollectionWithGuidStore) -> None:
        store.remove(self.id)
