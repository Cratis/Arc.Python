# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity of a book."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class BookId:
    """Identifies a book, and is the event source id of the book's events."""

    value: UUID

    @staticmethod
    def new() -> BookId:
        """A new, unique book identity."""
        return BookId(uuid4())
