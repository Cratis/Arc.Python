# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The whole Library on a Chronicle development kernel: commands append, Chronicle projects, queries read MongoDB.

Runs when ``CHRONICLE_CONNECTION_STRING`` is set (``chronicle://localhost:35000``), on a development kernel without
data (``docker compose down -v`` first): on a kernel that already holds data its registration can be refused.
It works in a tenant of its own, a namespace of the ``library`` event store, whose read models Chronicle projects into
the ``library+<tenant>`` database. ``CHRONICLE_MONGODB_URL`` names the MongoDB the kernel projects into (the one in the
development image by default).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from cratis_arc.testing import Scenario, user
from cratis_arc_chronicle import Chronicle
from cratis_arc_mongodb import MongoDB

from features.authors.author_id import AuthorId
from features.authors.listing.author import Author
from features.authors.registration.register_author import RegisterAuthor
from features.books.book_id import BookId
from features.books.borrowing.borrow_book import BorrowBook
from features.books.listing.book import Book
from features.books.registration.add_book import AddBook
from main import CHRONICLE_MONGODB_URL, EVENT_STORE, create_app

CONNECTION_STRING = os.environ.get("CHRONICLE_CONNECTION_STRING")

pytestmark = [
    pytest.mark.chronicle,
    pytest.mark.skipif(not CONNECTION_STRING, reason="CHRONICLE_CONNECTION_STRING is not set"),
]


async def eventually(read: Callable[[], Awaitable[Any]], expected: Any, timeout: float = 30.0) -> None:
    """Chronicle projects asynchronously: wait until ``read()`` answers ``expected``."""
    actual = None
    for _ in range(int(timeout * 10)):
        actual = await read()
        if actual == expected:
            return
        await asyncio.sleep(0.1)
    raise AssertionError(f"Expected {expected!r}, still {actual!r}")


async def test_an_author_and_a_book_reach_the_live_lists_and_the_book_can_be_borrowed() -> None:
    tenant = f"spec-{uuid.uuid4().hex[:8]}"
    chronicle = Chronicle(CONNECTION_STRING or "", event_store=EVENT_STORE)
    mongodb = MongoDB(url=CHRONICLE_MONGODB_URL, database=EVENT_STORE)
    arc = create_app(chronicle=chronicle, mongodb=mongodb)
    await chronicle.start()
    try:
        librarian = Scenario(arc, principal=user("ada", "Ada", roles=["Librarian"]), tenant_id=tenant)
        author_id, book_id = AuthorId.new(), BookId.new()

        registered = await librarian.execute(RegisterAuthor(id=author_id, name="Octavia Butler"))
        duplicate = await librarian.execute(RegisterAuthor(id=AuthorId.new(), name="OCTAVIA BUTLER"))
        added = await librarian.execute(AddBook(book_id=book_id, author_id=author_id, title="Kindred"))

        assert registered.is_success and added.is_success, (registered.to_wire(), added.to_wire())
        assert [r.reason_detail for r in duplicate.validation_results] == ["unique-author-name"]

        async def authors() -> list[str]:
            return [a.name for a in (await librarian.perform(Author.all_authors)).data or []]

        async def shelf() -> list[tuple[str, bool]]:
            books = (await librarian.perform(Book.books_for_author, author_id=author_id)).data or []
            return [(b.title, b.on_loan) for b in books]

        await eventually(authors, ["Octavia Butler"])
        await eventually(shelf, [("Kindred", False)])

        async def borrow() -> bool:
            return (await librarian.execute(BorrowBook(book_id=book_id, borrower="ada"))).is_success

        await eventually(borrow, True)  # the reducer folds BookAdded into the loan the command reads
        await eventually(shelf, [("Kindred", True)])
    finally:
        await chronicle.stop()
        connection = await mongodb.connections.connect(tenant)  # only this tenant's read models, never the default
        await connection.client.drop_database(connection.database)
        await mongodb.close()
