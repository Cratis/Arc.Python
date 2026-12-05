# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Demonstration-only in-memory collection, shared by the adding, removing and listing slices."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from cratis_arc import ObservableSubject

if TYPE_CHECKING:
    from .listing.observable_collection_with_guid_item import ObservableCollectionWithGuidItem


class ObservableCollectionWithGuidStore:
    """The items, as an observable whose items are matched by ``id`` for change sets. A singleton service."""

    def __init__(self) -> None:
        self.items: ObservableSubject[list[ObservableCollectionWithGuidItem]] = ObservableSubject([], identity_key="id")

    def add(self, item: ObservableCollectionWithGuidItem) -> None:
        """Append an item and tell every subscriber."""
        self.items.next([*self.items.value, item])

    def remove(self, id: UUID) -> None:  # noqa: A002
        """Remove the item with ``id`` and tell every subscriber."""
        self.items.next([item for item in self.items.value if item.id != id])
