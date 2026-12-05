# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing the books on an author's shelf: the read model Chronicle projects from the book events."""

from __future__ import annotations

from cratis_arc import Observable, query, read_model
from cratis_arc_mongodb import Collection, document
from cratis_chronicle import ProjectionBuilder, projection
from pydantic import BaseModel

from ...authors.author_id import AuthorId
from ..book_id import BookId
from ..borrowing.book_loan import BookBorrowed, BookReturned
from ..registration.add_book import BookAdded


@read_model
@document(collection="Book")
class Book(BaseModel):
    """A book on a shelf, and whether it is on loan."""

    id: BookId
    author_id: AuthorId
    title: str
    on_loan: bool = False

    @query
    async def books_for_author(author_id: AuthorId, books: Collection[Book]) -> Observable[list[Book]]:
        """The books of one author, pushed again each time Chronicle projects a change."""
        return await books.observe({"author_id": author_id}, sort="title")


@projection(Book)
class BookProjection:
    """A book per BookAdded event, marked on loan while it is borrowed."""

    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(BookAdded).set("author_id", from_="author_id").set("title", from_="title")
        builder.from_(BookBorrowed).set_value("on_loan", True)
        builder.from_(BookReturned).set_value("on_loan", False)
