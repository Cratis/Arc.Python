# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing the collection, live."""

from __future__ import annotations

from uuid import UUID

from cratis_arc import Observable, query, read_model
from pydantic import BaseModel

from ..observable_collection_with_guid_store import ObservableCollectionWithGuidStore


@read_model
class ObservableCollectionWithGuidItem(BaseModel):
    """An item of a collection, identified by a Guid, that clients see change as it does."""

    id: UUID
    label: str

    @query
    def all(store: ObservableCollectionWithGuidStore) -> Observable[list[ObservableCollectionWithGuidItem]]:
        """The collection, pushed again when an item is added or removed."""
        return store.items
