# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding an item."""

from __future__ import annotations

from cratis_arc import ValidationResult, command, validator
from pydantic import BaseModel, Field

from ..change_stream_store import ChangeStreamStore
from ..listing.change_stream_item import ChangeStreamItem


@command
class AddChangeStreamItem(BaseModel):
    """Add an item."""

    id: int
    label: str = Field(min_length=1, max_length=100)
    value: int

    def handle(self, store: ChangeStreamStore) -> None:
        store.add(ChangeStreamItem(id=self.id, label=self.label, value=self.value))


@validator(AddChangeStreamItem)
def id_is_free(command: AddChangeStreamItem, store: ChangeStreamStore) -> list[ValidationResult]:
    """Two items cannot share an id."""
    if any(item.id == command.id for item in store.items.value):
        return [ValidationResult.error(f"There already is an item {command.id}", ["id"])]
    return []
