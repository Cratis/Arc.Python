# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding a book to an author's shelf."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from cratis_arc import ValidationResult, command, validator
from cratis_chronicle import event_type
from pydantic import BaseModel, Field

from ...authors.author_id import AuthorId
from ..book_id import BookId


@event_type
@dataclass
class BookAdded:
    """A book was put on an author's shelf."""

    author_id: UUID
    title: str


@command
class AddBook(BaseModel):
    """Add a book to an author's shelf."""

    book_id: BookId = Field(json_schema_extra={"key": True})
    author_id: AuthorId
    title: str

    def handle(self) -> BookAdded:
        return BookAdded(author_id=self.author_id.value, title=self.title.strip())


@validator(AddBook)
def title_is_required(command: AddBook) -> ValidationResult | None:
    """A book needs a title."""
    return None if command.title.strip() else ValidationResult.error("A title is required", ["title"])
