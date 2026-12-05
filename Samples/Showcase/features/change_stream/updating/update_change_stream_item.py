# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Replacing the label and value of an item."""

from __future__ import annotations

from cratis_arc import Result, ValidationResult, command
from pydantic import BaseModel, Field

from ..change_stream_store import ChangeStreamStore
from ..listing.change_stream_item import ChangeStreamItem


@command
class UpdateChangeStreamItem(BaseModel):
    """Replace the label and value of an item."""

    id: int
    label: str = Field(min_length=1, max_length=100)
    value: int

    def handle(self, store: ChangeStreamStore) -> Result[None, ValidationResult]:
        if not store.replace(ChangeStreamItem(id=self.id, label=self.label, value=self.value)):
            return Result.failure(ValidationResult.error(f"There is no item {self.id}", ["id"]))
        return Result.success(None)
