# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing the items; with the delta transfer mode each change reaches the client as a change set."""

from __future__ import annotations

from cratis_arc import Observable, query, read_model
from pydantic import BaseModel

from ..change_stream_store import ChangeStreamStore


@read_model
class ChangeStreamItem(BaseModel):
    """An item whose additions, replacements and removals reach the client as a change set."""

    id: int
    label: str
    value: int

    @query
    def all(store: ChangeStreamStore) -> Observable[list[ChangeStreamItem]]:
        """Every item, pushed again on every change."""
        return store.items
