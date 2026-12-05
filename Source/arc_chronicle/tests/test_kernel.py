# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Against a Chronicle development kernel: CHRONICLE_CONNECTION_STRING=chronicle://localhost:35000."""

import asyncio
import os
import uuid

import pytest
from chronicle_library.books import AddBook, BookAdded, BookId, BookLoans, BorrowBook

from cratis_arc import Arc
from cratis_arc.testing import Scenario, user
from cratis_arc_chronicle import Chronicle

CONNECTION_STRING = os.environ.get("CHRONICLE_CONNECTION_STRING")

pytestmark = [
    pytest.mark.chronicle,
    pytest.mark.skipif(not CONNECTION_STRING, reason="CHRONICLE_CONNECTION_STRING is not set"),
]


async def wait_for(condition, timeout: float = 20.0):  # type: ignore[no-untyped-def]
    for _ in range(int(timeout * 10)):
        value = await condition()
        if value:
            return value
        await asyncio.sleep(0.1)
    raise AssertionError("Timed out")


async def test_a_command_appends_to_the_tenant_namespace_and_reads_the_reduced_read_model() -> None:
    chronicle = Chronicle(CONNECTION_STRING or "", event_store=f"arc-python-{uuid.uuid4().hex[:8]}")
    arc = Arc("Library", packages=["chronicle_library"]).use(chronicle)
    await chronicle.start()
    try:
        scenario = Scenario(arc, principal=user("u1", "Ada"), tenant_id="acme")
        book_id = BookId(uuid.uuid4())
        isbn = uuid.uuid4().hex

        added = await scenario.execute(AddBook(id=book_id, title="Dune", isbn=isbn))
        duplicate = await scenario.execute(AddBook(id=BookId(uuid.uuid4()), title="Dune", isbn=isbn))

        assert added.is_success, added.to_wire()
        assert [(r.reason, r.reason_detail) for r in duplicate.validation_results] == [
            ("constraintViolation", "unique-isbn")
        ]
        store = await chronicle.event_stores.get("acme")  # type: ignore[union-attr]
        [event] = await store.event_log.get_for_event_source_id(str(book_id.value))
        assert event.content == BookAdded("Dune", isbn)
        assert event.context.correlation_id == added.correlation_id
        assert event.context.caused_by.subject == "u1"

        await wait_for(lambda: store.read_models.get_instance_by_key(BookLoans, str(book_id.value)))
        borrowed = await scenario.execute(BorrowBook(book_id=book_id, borrower="ada"))
        assert borrowed.is_success, borrowed.to_wire()
    finally:
        await chronicle.stop()
