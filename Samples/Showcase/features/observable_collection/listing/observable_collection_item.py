# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing the collection, live."""

from __future__ import annotations

from cratis_arc import Observable, query, read_model
from pydantic import BaseModel

from ..observable_collection_store import ObservableCollectionStore


@read_model
class ObservableCollectionItem(BaseModel):
    """An item of a collection that clients see change as it does."""

    id: int
    label: str

    @query
    def all(store: ObservableCollectionStore) -> Observable[list[ObservableCollectionItem]]:
        """The collection, pushed again when an item is added or removed."""
        return store.items
