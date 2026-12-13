# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Against a Chronicle development kernel: CHRONICLE_CONNECTION_STRING=chronicle://localhost:35000."""

import asyncio
import os
import uuid
from dataclasses import dataclass

import pytest
from chronicle_library.books import (
    HANDLED,
    AddBook,
    AddedBooks,
    BookAdded,
    BookId,
    BookLoans,
    BookShelved,
    BorrowBook,
    CatalogOptions,
    ShelfFilled,
)
from cratis_arc import Arc
from cratis_arc.testing import Scenario, user
from cratis_arc_chronicle import Chronicle
from cratis_arc_mongodb import MongoDB, document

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


async def test_a_rehearsal_has_its_own_event_store_and_its_reactors_run_in_it() -> None:
    chronicle = Chronicle(CONNECTION_STRING or "", event_store=f"arc-python-{uuid.uuid4().hex[:8]}")
    arc = (
        Arc("Library", packages=["chronicle_library"])
        .with_rehearsal("Staging", allow_merge=True)
        .use_configuration(
            {"Catalog": {"Source": "live"}, "rehearsals": {"Staging": {"Catalog": {"Source": "sandbox"}}}}
        )
    )
    arc.add_rehearsal_options(CatalogOptions, "Catalog")
    arc.services.add_transient(AddedBooks)
    arc.use(chronicle)
    await chronicle.start()
    try:
        scenario = Scenario(arc, principal=user("u1", "Ada"))
        in_staging, in_production = BookId(uuid.uuid4()), BookId(uuid.uuid4())
        staging_isbn, production_isbn = uuid.uuid4().hex, uuid.uuid4().hex
        with arc.enter_rehearsal("Staging"):
            added = await scenario.execute(AddBook(id=in_staging, title="Dune", isbn=staging_isbn))
        assert added.is_success, added.to_wire()
        production_added = await scenario.execute(AddBook(id=in_production, title="Emma", isbn=production_isbn))
        assert production_added.is_success, production_added.to_wire()

        production = await chronicle.event_stores.get("Default")  # type: ignore[union-attr]
        staging = await chronicle.event_stores.get("Default~staging")  # type: ignore[union-attr]
        assert await production.event_log.get_for_event_source_id(str(in_staging.value)) == []
        [event] = await staging.event_log.get_for_event_source_id(str(in_staging.value))
        assert event.content == BookAdded("Dune", staging_isbn)
        assert (event.context.rehearsal or "").lower() == "staging"

        def handled(isbn: str) -> object:
            async def find() -> object:
                return next((h for h in HANDLED if h[3] == isbn), None)

            return find

        source, rehearsal, event_rehearsal, _ = await wait_for(handled(staging_isbn))  # type: ignore[misc]
        assert (source, rehearsal, (event_rehearsal or "").lower()) == ("sandbox", "Staging", "staging")
        source, rehearsal, event_rehearsal, _ = await wait_for(handled(production_isbn))  # type: ignore[misc]
        assert (source, rehearsal, event_rehearsal) == ("live", None, None)
    finally:
        await chronicle.stop()


MONGODB_URL = os.environ.get("MONGODB_URL")


@document(collection="Shelf")
@dataclass
class StoredShelf:
    """The Shelf read model as Chronicle stores it."""

    id: str
    name: str = ""


@pytest.mark.skipif(not MONGODB_URL, reason="MONGODB_URL (the kernel's MongoDB) is not set")
async def test_a_rehearsal_reads_its_read_models_on_top_of_production() -> None:
    event_store = f"arc-python-{uuid.uuid4().hex[:8]}"
    chronicle = Chronicle(CONNECTION_STRING or "", event_store=event_store)
    mongodb = MongoDB(url=MONGODB_URL, database=event_store)
    arc = Arc("Library", packages=["chronicle_library"]).with_rehearsal("Staging").use(chronicle).use(mongodb)
    await chronicle.start()
    try:
        production = await chronicle.event_stores.get("Default")  # type: ignore[union-attr]
        for shelf, name in (("s1", "Fiction"), ("s2", "Poetry")):
            await production.event_log.append(shelf, BookShelved(shelf=name))
        with arc.enter_rehearsal("Staging"):
            staging = await chronicle.event_store_for(arc.context())
        await staging.event_log.append("s1", ShelfFilled(book="b1"))
        await staging.event_log.append("s2", BookShelved(shelf="Drama"))
        await staging.event_log.append("s3", BookShelved(shelf="Essays"))

        shelves = mongodb.collection(StoredShelf)
        in_staging = mongodb.collection(StoredShelf, rehearsal="Staging")

        async def names(collection: object, expected: list[str]) -> object:
            async def read() -> object:
                found = sorted(s.name for s in await collection.find())  # type: ignore[attr-defined]
                return found if found == expected else None

            return await wait_for(read)

        assert await names(shelves, ["Fiction", "Poetry"])
        assert await names(in_staging, ["Drama", "Essays"])
        assert await in_staging.count() == 2
        assert await in_staging.find_by_id("s1") is None
    finally:
        await chronicle.stop()
        await mongodb.close()
