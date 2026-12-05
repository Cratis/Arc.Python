# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Demonstration-only in-memory items, shared by the adding, updating, removing and listing slices."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cratis_arc import ObservableSubject

if TYPE_CHECKING:
    from .listing.change_stream_item import ChangeStreamItem


class ChangeStreamStore:
    """The items, as an observable whose items are matched by ``id``, so the hubs send change sets."""

    def __init__(self) -> None:
        self.items: ObservableSubject[list[ChangeStreamItem]] = ObservableSubject([], identity_key="id")

    def add(self, item: ChangeStreamItem) -> None:
        """Append an item and tell every subscriber."""
        self.items.next([*self.items.value, item])

    def replace(self, item: ChangeStreamItem) -> bool:
        """Replace the item with the id of ``item``; whether there was one."""
        found = any(existing.id == item.id for existing in self.items.value)
        self.items.next([item if existing.id == item.id else existing for existing in self.items.value])
        return found

    def remove(self, id: int) -> None:  # noqa: A002
        """Remove the item with ``id`` and tell every subscriber."""
        self.items.next([item for item in self.items.value if item.id != id])
