# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Against a Chronicle development kernel: CHRONICLE_CONNECTION_STRING=chronicle://localhost:35000."""

import asyncio
import os
import uuid
from dataclasses import dataclass, replace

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
from chronicle_library.simulations import LEASE
from cratis_arc import Arc
from cratis_arc.rehearsals import branch_suffix_for
from cratis_arc.testing import Scenario, user
from cratis_arc_chronicle import BranchCannotStartInABranch, Branches, Chronicle
from cratis_arc_mongodb import Collection, MongoDB, document
from cratis_chronicle.branches import BranchStatus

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


def shelf_names(collection: object, expected: list[str]) -> object:
    async def read() -> object:
        found = sorted(s.name for s in await collection.find())  # type: ignore[attr-defined]
        return found if found == expected else None

    return read


async def started_with_mongodb(*rehearsals: str) -> tuple[Arc, Chronicle, MongoDB]:
    event_store = f"arc-python-{uuid.uuid4().hex[:8]}"
    chronicle = Chronicle(CONNECTION_STRING or "", event_store=event_store)
    mongodb = MongoDB(url=MONGODB_URL, database=event_store)
    arc = Arc("Library", packages=["chronicle_library"])
    for rehearsal in rehearsals:
        arc.with_rehearsal(rehearsal)
    arc.use(chronicle).use(mongodb)
    await chronicle.start()
    return arc, chronicle, mongodb


@pytest.mark.skipif(not MONGODB_URL, reason="MONGODB_URL (the kernel's MongoDB) is not set")
async def test_work_in_a_branch_of_production_appends_to_it_and_reads_production_at_the_fork_point() -> None:
    arc, chronicle, mongodb = await started_with_mongodb()
    try:
        production = await chronicle.event_stores.get("Default")  # type: ignore[union-attr]
        shelves = mongodb.resolve_service(Collection[StoredShelf], arc.context())
        for shelf, name in (("s1", "Fiction"), ("s2", "Poetry")):
            await production.event_log.append(shelf, BookShelved(shelf=name))
        assert await wait_for(shelf_names(shelves, ["Fiction", "Poetry"]))

        branches = Branches(chronicle, arc.context())
        branch_id = uuid.uuid4().hex
        branch = await branches.start("Simulation", branch_id, LEASE, tags=["pricing"])
        assert (branch.origin, branch.tags, branch.status) == ("Main", ("pricing",), BranchStatus.ACTIVE)
        assert branch.namespace == f"Default~main~{branch_suffix_for(branch_id)}"
        await production.event_log.append("s4", BookShelved(shelf="After"))

        scenario = Scenario(arc, principal=user("u1", "Ada"))
        book = BookId(uuid.uuid4())
        with branches.enter(branch):
            in_branch = await chronicle.event_store_for(arc.context())
            assert in_branch.namespace == branch.namespace
            await in_branch.event_log.append("s2", BookShelved(shelf="Poetry in the branch"))
            await in_branch.event_log.append("s3", BookShelved(shelf="New in the branch"))
            await in_branch.event_log.append("s1", ShelfFilled(book="b1"))
            added = await scenario.execute(AddBook(id=book, title="Dune", isbn=uuid.uuid4().hex))
            assert added.is_success, added.to_wire()
            # Production at the fork point, less what the branch removed, under what the branch changed.
            assert await wait_for(shelf_names(shelves, ["New in the branch", "Poetry in the branch"]))
            with pytest.raises(BranchCannotStartInABranch):
                await branches.start("Simulation", uuid.uuid4().hex, LEASE)
        assert await wait_for(shelf_names(shelves, ["After", "Fiction", "Poetry"]))

        [appended] = await in_branch.event_log.get_for_event_source_id(str(book.value))
        assert isinstance(appended.content, BookAdded)
        assert await production.event_log.get_for_event_source_id(str(book.value)) == []
        assert await production.event_log.get_for_event_source_id("s3") == []

        assert [b.id for b in await branches.get_open("Simulation")] == [branch_id]
        assert (await branch.renew()).status == BranchStatus.ACTIVE
        assert (await branch.discard()).status == BranchStatus.DISCARDED
        assert await branches.get_open("Simulation") == []
    finally:
        await chronicle.stop()
        await mongodb.close()


@pytest.mark.skipif(not MONGODB_URL, reason="MONGODB_URL (the kernel's MongoDB) is not set")
async def test_a_branch_started_in_a_rehearsal_sees_the_rehearsal() -> None:
    arc, chronicle, mongodb = await started_with_mongodb("Staging")
    try:
        production = await chronicle.event_stores.get("Default")  # type: ignore[union-attr]
        for shelf, name in (("s1", "Fiction"), ("s2", "Poetry")):
            await production.event_log.append(shelf, BookShelved(shelf=name))
        shelves = mongodb.resolve_service(Collection[StoredShelf], arc.context())
        assert await wait_for(shelf_names(shelves, ["Fiction", "Poetry"]))
        with arc.enter_rehearsal("Staging"):
            staging = await chronicle.event_store_for(arc.context())
            await staging.event_log.append("s2", BookShelved(shelf="Drama"))
            assert await wait_for(shelf_names(shelves, ["Drama", "Fiction"]))
            branches = Branches(chronicle, arc.context())
            branch = await branches.start("Simulation", uuid.uuid4().hex, LEASE)
        assert branch.origin == "Staging"
        assert branch.namespace.startswith("Default~staging~")

        with branches.enter(branch):
            in_branch = await chronicle.event_store_for(arc.context())
            await in_branch.event_log.append("s5", BookShelved(shelf="In the branch"))
            await in_branch.event_log.append("s1", ShelfFilled(book="b1"))
            assert await wait_for(shelf_names(shelves, ["Drama", "In the branch"]))
        [event] = await in_branch.event_log.get_for_event_source_id("s5")
        assert (event.context.rehearsal or "").lower() == "staging"
        assert await staging.event_log.get_for_event_source_id("s5") == []
        assert (await branch.discard()).status == BranchStatus.DISCARDED
    finally:
        await chronicle.stop()
        await mongodb.close()


async def test_a_branch_merged_through_arc_appends_its_events_to_production() -> None:
    chronicle = Chronicle(CONNECTION_STRING or "", event_store=f"arc-python-{uuid.uuid4().hex[:8]}")
    arc = Arc("Library", packages=["chronicle_library"]).use(chronicle)
    await chronicle.start()
    try:
        branches = Branches(chronicle, arc.context())
        branch = await branches.start("Simulation", uuid.uuid4().hex, LEASE)
        book = BookId(uuid.uuid4())
        with branches.enter(branch):
            added = await Scenario(arc).execute(AddBook(id=book, title="Dune", isbn=uuid.uuid4().hex))
            assert added.is_success, added.to_wire()
        production = await chronicle.event_stores.get("Default")  # type: ignore[union-attr]
        assert await production.event_log.get_for_event_source_id(str(book.value)) == []
        assert (await branch.merge()).status == BranchStatus.MERGED
        [merged] = await production.event_log.get_for_event_source_id(str(book.value))
        assert isinstance(merged.content, BookAdded)
    finally:
        await chronicle.stop()


@pytest.mark.skipif(not MONGODB_URL, reason="MONGODB_URL (the kernel's MongoDB) is not set")
async def test_a_branch_of_production_sees_an_instance_production_changed_after_the_fork_as_it_was() -> None:
    arc, chronicle, mongodb = await started_with_mongodb()
    try:
        production = await chronicle.event_stores.get("Default")  # type: ignore[union-attr]
        shelves = mongodb.resolve_service(Collection[StoredShelf], arc.context())
        await production.event_log.append("s1", BookShelved(shelf="Fiction"))
        assert await wait_for(shelf_names(shelves, ["Fiction"]))
        branches = Branches(chronicle, arc.context())
        branch = await branches.start("Simulation", uuid.uuid4().hex, LEASE)
        with branches.enter(branch):
            in_branch = await chronicle.event_store_for(arc.context())
            await in_branch.event_log.append("s9", BookShelved(shelf="In the branch"))
            assert await wait_for(shelf_names(shelves, ["Fiction", "In the branch"]))
        await production.event_log.append("s1", BookShelved(shelf="Changed after the fork"))
        await production.event_log.append("s8", BookShelved(shelf="Added after the fork"))
        assert await wait_for(shelf_names(shelves, ["Added after the fork", "Changed after the fork"]))
        with branches.enter(branch):
            assert await wait_for(shelf_names(shelves, ["Fiction", "In the branch"]))
        assert (await branch.discard()).status == BranchStatus.DISCARDED
    finally:
        await chronicle.stop()
        await mongodb.close()


async def test_an_actor_on_behalf_of_a_user_is_recorded_as_the_cause_on_behalf_of_the_user() -> None:
    chronicle = Chronicle(CONNECTION_STRING or "", event_store=f"arc-python-{uuid.uuid4().hex[:8]}")
    arc = Arc("Library", packages=["chronicle_library"]).use(chronicle)
    await chronicle.start()
    try:
        represented = replace(user("user-id", "User"), actor=user("support-person-id", "Support"))
        book = BookId(uuid.uuid4())
        added = await Scenario(arc, principal=represented).execute(
            AddBook(id=book, title="Dune", isbn=uuid.uuid4().hex)
        )
        assert added.is_success, added.to_wire()
        production = await chronicle.event_stores.get("Default")  # type: ignore[union-attr]
        [event] = await production.event_log.get_for_event_source_id(str(book.value))
        caused_by = event.context.caused_by
        assert caused_by is not None and caused_by.subject == "support-person-id"
        assert caused_by.on_behalf_of is not None and caused_by.on_behalf_of.subject == "user-id"
    finally:
        await chronicle.stop()
