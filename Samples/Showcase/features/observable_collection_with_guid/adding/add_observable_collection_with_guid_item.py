# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding an item to the collection."""

from __future__ import annotations

from uuid import UUID

from cratis_arc import ValidationResult, command, validator
from pydantic import BaseModel, Field

from ..listing.observable_collection_with_guid_item import ObservableCollectionWithGuidItem
from ..observable_collection_with_guid_store import ObservableCollectionWithGuidStore


@command
class AddObservableCollectionWithGuidItem(BaseModel):
    """Append an item to the collection."""

    id: UUID
    label: str = Field(min_length=1, max_length=100)

    def handle(self, store: ObservableCollectionWithGuidStore) -> None:
        store.add(ObservableCollectionWithGuidItem(id=self.id, label=self.label))


@validator(AddObservableCollectionWithGuidItem)
def id_is_free(
    command: AddObservableCollectionWithGuidItem, store: ObservableCollectionWithGuidStore
) -> list[ValidationResult]:
    """Two items cannot share an id."""
    if any(item.id == command.id for item in store.items.value):
        return [ValidationResult.error(f"There already is an item {command.id}", ["id"])]
    return []
