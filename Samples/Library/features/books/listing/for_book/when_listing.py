# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing the books of an author that Chronicle projected into MongoDB."""

import pytest
from cratis_arc.testing import Scenario
from cratis_arc_mongodb import MongoDB

from features.authors.author_id import AuthorId
from features.books.book_id import BookId
from features.books.listing.book import Book

pytestmark = pytest.mark.mongodb


async def test_only_the_books_of_the_author_are_listed_by_title(reader: Scenario, mongodb: MongoDB) -> None:
    octavia, ursula = AuthorId.new(), AuthorId.new()
    books = mongodb.collection(Book)
    await books.insert(Book(id=BookId.new(), author_id=octavia, title="Kindred", on_loan=True))
    await books.insert(Book(id=BookId.new(), author_id=ursula, title="The Dispossessed"))
    await books.insert(Book(id=BookId.new(), author_id=octavia, title="Dawn"))

    result = await reader.perform(Book.books_for_author, author_id=octavia)

    assert [(book.title, book.on_loan) for book in result.data] == [("Dawn", False), ("Kindred", True)]
