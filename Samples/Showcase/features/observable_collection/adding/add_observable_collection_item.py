# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding an item to the collection."""

from __future__ import annotations

from cratis_arc import ValidationResult, command, validator
from pydantic import BaseModel, Field

from ..listing.observable_collection_item import ObservableCollectionItem
from ..observable_collection_store import ObservableCollectionStore


@command
class AddObservableCollectionItem(BaseModel):
    """Append an item to the collection."""

    id: int
    label: str = Field(min_length=1, max_length=100)

    def handle(self, store: ObservableCollectionStore) -> None:
        store.add(ObservableCollectionItem(id=self.id, label=self.label))


@validator(AddObservableCollectionItem)
def id_is_free(command: AddObservableCollectionItem, store: ObservableCollectionStore) -> list[ValidationResult]:
    """Two items cannot share an id."""
    if any(item.id == command.id for item in store.items.value):
        return [ValidationResult.error(f"There already is an item {command.id}", ["id"])]
    return []
