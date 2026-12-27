# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Reading read models in a rehearsal: the rehearsal's on top of production's, less what it removed."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from arc_mongodb_fixtures.authors import Author, AuthorId, Genre
from bson import Binary
from cratis_arc import Arc, QueryContext
from cratis_arc.rehearsals import (
    REHEARSAL_HEADER,
    ReadModelOverlay,
    ReadModelOverlayLayer,
    branch_suffix_for,
    current_read_model_overlay,
    enter_read_model_overlay,
)
from cratis_arc.results import Paging, Sorting
from cratis_arc_mongodb import Collection, MongoDB
from cratis_arc_mongodb.codec import to_document
from cratis_arc_mongodb.overlay import (
    LAST_HANDLED_EVENT_SEQUENCE_NUMBER_FIELD,
    LAYER_FIELD,
    TombstoneLocation,
    chronicle_tombstones,
    overlay_ids,
    overlay_stages,
)
from pymongo.asynchronous.collection import AsyncCollection

# -- the pipeline ---------------------------------------------------------------------------------------------------


def test_the_stages_hide_what_the_rehearsal_removed_and_prefer_its_documents() -> None:
    stages = overlay_stages("authors", ReadModelOverlay.for_rehearsal("Staging"), [["a", "a", 1]])
    assert stages == [
        {"$match": {"_id": {"$nin": ["a", 1]}}},
        {"$set": {LAYER_FIELD: 1}},
        {"$unionWith": {"coll": "authors~staging", "pipeline": [{"$set": {LAYER_FIELD: 0}}]}},
        {"$sort": {"_id": 1, LAYER_FIELD: 1}},
        {"$group": {"_id": "$_id", "__cratisOverlayDocument": {"$first": "$$ROOT"}}},
        {"$replaceWith": "$__cratisOverlayDocument"},
        {"$unset": LAYER_FIELD},
    ]
    assert overlay_stages("authors", ReadModelOverlay.for_rehearsal("staging"), [[]])[0] == {"$set": {LAYER_FIELD: 1}}


def test_a_branch_of_production_sees_production_at_its_fork_point() -> None:
    overlay = ReadModelOverlay.for_branch("simulation-1", fork_point=41)
    stages = overlay_stages("authors", overlay, [["gone"]])
    assert stages[:4] == [
        {"$match": {"_id": {"$nin": ["gone"]}}},
        {
            "$match": {
                "$or": [
                    {LAST_HANDLED_EVENT_SEQUENCE_NUMBER_FIELD: {"$exists": False}},
                    {LAST_HANDLED_EVENT_SEQUENCE_NUMBER_FIELD: {"$lte": 41}},
                ]
            }
        },
        {"$set": {LAYER_FIELD: 1}},
        {"$unionWith": {"coll": "authors~hrjj3msa7y", "pipeline": [{"$set": {LAYER_FIELD: 0}}]}},
    ]


def test_a_branch_of_a_rehearsal_sees_the_branch_then_the_rehearsal_live() -> None:
    overlay = ReadModelOverlay.for_branch("a", "Staging", fork_point=41)
    assert overlay.fork_point is None
    assert overlay.suffixes == ("staging~zklycewkdo", "staging")
    stages = overlay_stages("authors", overlay, [["in-branch"], ["in-rehearsal"]])
    assert stages[:4] == [
        {"$match": {"_id": {"$nin": ["in-branch", "in-rehearsal"]}}},
        {"$set": {LAYER_FIELD: 2}},
        {"$unionWith": {"coll": "authors~staging~zklycewkdo", "pipeline": [{"$set": {LAYER_FIELD: 0}}]}},
        {
            "$unionWith": {
                "coll": "authors~staging",
                "pipeline": [{"$match": {"_id": {"$nin": ["in-branch"]}}}, {"$set": {LAYER_FIELD: 1}}],
            }
        },
    ]


@pytest.mark.parametrize(
    "overlay",
    [ReadModelOverlay.for_rehearsal("staging"), ReadModelOverlay.for_branch("run-1", fork_point=41)],
    ids=["rehearsal", "branch"],
)
@pytest.mark.parametrize(("limit", "expected_limits"), [(-2, [2]), (0, [])], ids=["negative", "zero"])
async def test_find_in_an_overlay_sends_only_a_positive_limit_to_mongodb(
    monkeypatch: pytest.MonkeyPatch, overlay: ReadModelOverlay, limit: int, expected_limits: list[int]
) -> None:
    cursor = MagicMock()
    cursor.__aiter__.return_value = []
    aggregate = AsyncMock(return_value=cursor)
    monkeypatch.setattr(AsyncCollection, "aggregate", aggregate)
    mongodb = MongoDB(url="mongodb://localhost", database="library", tombstones=lambda *_: None)

    try:
        await mongodb.collection(Author, overlay=overlay).find(limit=limit)
    finally:
        await mongodb.close()

    aggregate.assert_awaited_once()
    pipeline = aggregate.await_args.args[0]
    assert [stage["$limit"] for stage in pipeline if "$limit" in stage] == expected_limits


def test_canonical_keys_become_the_ids_documents_store() -> None:
    from cratis_arc_mongodb.naming import naming_policy

    key = str(uuid.uuid4())
    ids = overlay_ids(Author, [key, "not-a-uuid"], naming_policy("camel_case"))
    assert ids == [key, Binary.from_uuid(uuid.UUID(key)), "not-a-uuid"]


def test_chronicle_keeps_the_tombstones_in_the_rehearsal_event_store_database() -> None:
    mongodb = MongoDB(url="mongodb://localhost", database="library")
    assert chronicle_tombstones(None, "staging", mongodb) == TombstoneLocation(
        "library+es+Default~staging", "branch-tombstones"
    )
    assert chronicle_tombstones("acme", "staging", mongodb).database == "library+es+acme~staging"
    rehearsal = ReadModelOverlayLayer.for_rehearsal("Staging")
    assert chronicle_tombstones(None, rehearsal, mongodb) == TombstoneLocation("library+es+Default~staging")


def test_chronicle_keeps_the_tombstones_of_a_branch_with_the_event_store_of_its_origin() -> None:
    mongodb = MongoDB(url="mongodb://localhost", database="library")
    of_production = ReadModelOverlayLayer.for_branch("abcdefghij")
    of_staging = ReadModelOverlayLayer.for_branch("abcdefghij", "Staging")
    assert chronicle_tombstones(None, of_production, mongodb) == TombstoneLocation(
        "library+es+Default", "branch-tombstones~abcdefghij"
    )
    assert chronicle_tombstones("acme", of_staging, mongodb) == TombstoneLocation(
        "library+es+acme~staging", "branch-tombstones~abcdefghij"
    )


def test_mongodb_refuses_both_kinds_of_tombstone_locator() -> None:
    with pytest.raises(ValueError):
        MongoDB(
            url="mongodb://localhost",
            database="library",
            tombstones=chronicle_tombstones,
            layer_tombstones=chronicle_tombstones,
        )


# -- against MongoDB ------------------------------------------------------------------------------------------------


def author(name: str, author_id: AuthorId | None = None, genre: Genre = Genre.FICTION) -> Author:
    return Author(id=author_id or AuthorId(uuid.uuid4()), first_name=name, genre=genre)


async def seed(mongodb: MongoDB, tenant: str | None = None) -> dict[str, Author]:
    """Production has Ada, Bo and Cy. Staging renamed Bo to Bea, added Di and removed Cy."""
    ada, bo, cy = author("Ada"), author("Bo"), author("Cy")
    production: Collection[Author] = mongodb.collection(Author, tenant)
    await production.insert_many([ada, bo, cy])
    raw = await production.get()
    staging = raw.database["author~staging"]
    bea, di = author("Bea", bo.id), author("Di", genre=Genre.POETRY)
    await staging.insert_many([to_document(bea, mongodb.policy), to_document(di, mongodb.policy)])
    location = chronicle_tombstones(tenant, "staging", mongodb)
    tombstones = raw.database.client[location.database][location.collection]
    await tombstones.insert_one({"suffix": "staging", "container": "author", "key": str(cy.id.value)})
    await tombstones.insert_one({"suffix": "staging", "container": "book", "key": str(ada.id.value)})
    return {"ada": ada, "bo": bo, "cy": cy, "bea": bea, "di": di}


async def drop_tombstones(mongodb: MongoDB, tenant: str | None = None) -> None:
    connection = await mongodb.connections.connect(tenant)
    await connection.client.drop_database(chronicle_tombstones(tenant, "staging", mongodb).database)


@pytest.mark.mongodb
async def test_reads_in_a_rehearsal_see_it_on_top_of_production(mongodb: MongoDB) -> None:
    seeded = await seed(mongodb)
    try:
        staging: Collection[Author] = mongodb.collection(Author, rehearsal="Staging")
        production: Collection[Author] = mongodb.collection(Author)
        assert [a.first_name for a in await staging.find(sort="first_name")] == ["Ada", "Bea", "Di"]
        assert [a.first_name for a in await production.find(sort="first_name")] == ["Ada", "Bo", "Cy"]
        # A changed instance is filtered on what the rehearsal has.
        assert await staging.find({"first_name": "Bo"}) == []
        assert await staging.count() == 3 and await staging.count({"genre": Genre.POETRY}) == 1
        assert (await staging.find_by_id(seeded["bo"].id)).first_name == "Bea"  # type: ignore[union-attr]
        assert await staging.find_by_id(seeded["cy"].id) is None
        first = await staging.find_one(sort="-first_name")
        assert first is not None and first.first_name == "Di"
        assert [a.first_name for a in await staging.find(sort="first_name", skip=1, limit=1)] == ["Bea"]
        # Writes go to production.
        await staging.insert(author("Eve"))
        assert await production.count() == 4
    finally:
        await drop_tombstones(mongodb)


@pytest.mark.mongodb
async def test_a_string_tombstone_locator_still_finds_the_rehearsal_tombstones(mongodb: MongoDB) -> None:
    def locate(tenant: str | None, rehearsal: str, extension: MongoDB) -> TombstoneLocation | None:
        assert type(rehearsal) is str
        if rehearsal.startswith("stag") and rehearsal.upper() == "STAGING":
            return TombstoneLocation(f"{extension.database}+es+{tenant or 'Default'}~" + rehearsal.lower())
        return None

    configured = MongoDB(url=mongodb.url, database=mongodb.database, tombstones=locate)
    try:
        await seed(mongodb)
        staging: Collection[Author] = configured.collection(Author, rehearsal="Staging")
        assert [a.first_name for a in await staging.find(sort="first_name")] == ["Ada", "Bea", "Di"]

        observable = await staging.observe(sort="first_name")
        iterator = observable.subscribe()
        try:
            assert [a.first_name for a in await asyncio.wait_for(anext(iterator), 10)] == ["Ada", "Bea", "Di"]
        finally:
            await iterator.aclose()
    finally:
        await configured.close()
        await drop_tombstones(mongodb)


@pytest.mark.mongodb
async def test_a_query_in_a_rehearsal_pages_what_the_rehearsal_sees(arc: Arc, mongodb: MongoDB) -> None:
    arc.with_rehearsal("Staging")
    await seed(mongodb)
    try:
        context = arc.context(
            query=QueryContext(paging=Paging(page=0, page_size=2), sorting=Sorting("firstName")),
            rehearsal="Staging",
        )
        result = await arc.perform("ArcMongodbFixtures.Authors.Author.AllAuthors", context)
        assert [a.first_name for a in result.data] == ["Ada", "Bea"]
        assert result.paging.total_items == 3
        transport = httpx.ASGITransport(app=arc.asgi())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            route = "/api/authors/by-genre?genre=poetry"
            body = (await client.get(route, headers={REHEARSAL_HEADER: "staging"})).json()
            assert [a["firstName"] for a in body["data"]] == ["Di"]
            assert (await client.get(route)).json()["data"] == []
    finally:
        await drop_tombstones(mongodb)


@pytest.mark.mongodb
async def test_a_tenant_reads_its_own_rehearsal(mongodb: MongoDB) -> None:
    await seed(mongodb, "acme")
    try:
        staging: Collection[Author] = mongodb.collection(Author, "acme", rehearsal="staging")
        assert [a.first_name for a in await staging.find(sort="first_name")] == ["Ada", "Bea", "Di"]
        assert await mongodb.collection(Author, rehearsal="staging").find() == []
    finally:
        await drop_tombstones(mongodb, "acme")


@pytest.mark.mongodb
async def test_observing_in_a_rehearsal_follows_the_rehearsal_and_its_tombstones(mongodb: MongoDB) -> None:
    seeded = await seed(mongodb)
    try:
        staging: Collection[Author] = mongodb.collection(Author, rehearsal="staging")
        observable = await staging.observe(sort="first_name")
        iterator = observable.subscribe()

        async def next_names() -> list[str]:
            return [a.first_name for a in await asyncio.wait_for(anext(iterator), 10)]

        assert await next_names() == ["Ada", "Bea", "Di"]
        raw = await staging.get()
        await raw.database["author~staging"].insert_one(to_document(author("Fay"), mongodb.policy))
        assert await next_names() == ["Ada", "Bea", "Di", "Fay"]
        location = chronicle_tombstones(None, "staging", mongodb)
        tombstones: Any = raw.database.client[location.database][location.collection]
        await tombstones.insert_one({"suffix": "staging", "container": "author", "key": str(seeded["ada"].id.value)})
        assert await next_names() == ["Bea", "Di", "Fay"]
        await iterator.aclose()
        assert mongodb._watchers == {}
    finally:
        await drop_tombstones(mongodb)


async def seed_branches(mongodb: MongoDB) -> tuple[dict[str, Author], str]:
    """Production has Dee (changed at 3), Bo (at 10) and, after the fork point 10, Cy (at 12) and Ada (at 15), whose
    old version (at 5) Chronicle copied into the branch of production. That branch renamed Bo to Bob and removed Dee.
    Staging renamed Bo to Bea; its branch added Gil and removed Bea."""
    ada, bo, cy, dee = author("Ada"), author("Bo"), author("Cy"), author("Dee")
    production: Collection[Author] = mongodb.collection(Author)
    raw = await production.get()

    def at(document: Author, sequence_number: int) -> dict[str, Any]:
        return {**to_document(document, mongodb.policy), LAST_HANDLED_EVENT_SEQUENCE_NUMBER_FIELD: sequence_number}

    await raw.insert_many([at(author("Ada 2", ada.id), 15), at(bo, 10), at(cy, 12), at(dee, 3)])
    branch = branch_suffix_for("run-1")
    await raw.database[f"author~{branch}"].insert_many([at(ada, 5), at(author("Bob", bo.id), 11)])
    await raw.database["author~staging"].insert_one(to_document(author("Bea", bo.id), mongodb.policy))
    gil = author("Gil")
    await raw.database[f"author~staging~{branch}"].insert_one(to_document(gil, mongodb.policy))

    client = raw.database.client
    of_production = chronicle_tombstones(None, ReadModelOverlayLayer.for_branch(branch), mongodb)
    await client[of_production.database][of_production.collection].insert_one(
        {"suffix": branch, "container": "author", "key": str(dee.id.value)}
    )
    of_staging = chronicle_tombstones(None, ReadModelOverlayLayer.for_branch(branch, "Staging"), mongodb)
    await client[of_staging.database][of_staging.collection].insert_one(
        {"suffix": f"staging~{branch}", "container": "author", "key": str(bo.id.value)}
    )
    return {"ada": ada, "bo": bo, "cy": cy, "gil": gil}, branch


async def drop_branch_tombstones(mongodb: MongoDB) -> None:
    connection = await mongodb.connections.connect(None)
    for database in ("Default", "Default~staging"):
        await connection.client.drop_database(f"{mongodb.database}+es+{database}")


@pytest.mark.mongodb
async def test_a_branch_of_production_reads_production_at_its_fork_point(mongodb: MongoDB) -> None:
    await seed_branches(mongodb)
    try:
        branch: Collection[Author] = mongodb.collection(Author, overlay=ReadModelOverlay.for_branch("run-1", None, 10))
        # Cy came after the fork point and Ada is seen as it was then; the branch removed Dee and renamed Bo.
        assert [a.first_name for a in await branch.find(sort="first_name")] == ["Ada", "Bob"]
        assert await branch.count() == 2
        production: Collection[Author] = mongodb.collection(Author)
        assert [a.first_name for a in await production.find(sort="first_name")] == ["Ada 2", "Bo", "Cy", "Dee"]
    finally:
        await drop_branch_tombstones(mongodb)


@pytest.mark.mongodb
async def test_a_branch_of_a_rehearsal_reads_the_branch_then_the_rehearsal_live(mongodb: MongoDB) -> None:
    seeded, _ = await seed_branches(mongodb)
    try:
        branch: Collection[Author] = mongodb.collection(Author, overlay=ReadModelOverlay.for_branch("run-1", "Staging"))
        # The branch removed Bea, so Staging's Bea and production's Bo are both hidden; production is seen live.
        assert [a.first_name for a in await branch.find(sort="first_name")] == ["Ada 2", "Cy", "Dee", "Gil"]
        assert await branch.find_by_id(seeded["bo"].id) is None
        assert (await branch.find_by_id(seeded["gil"].id)).first_name == "Gil"  # type: ignore[union-attr]
    finally:
        await drop_branch_tombstones(mongodb)


@pytest.mark.mongodb
async def test_a_layer_aware_tombstone_locator_finds_the_branch_tombstones(mongodb: MongoDB) -> None:
    overlay = ReadModelOverlay.for_branch("run-1", "Staging")
    locations: dict[ReadModelOverlayLayer, TombstoneLocation] = {}

    def locate(tenant: str | None, layer: ReadModelOverlayLayer, extension: MongoDB) -> TombstoneLocation:
        assert any(layer is expected for expected in overlay.layers)
        return locations[layer]

    configured = MongoDB(url=mongodb.url, database=mongodb.database, layer_tombstones=locate)
    try:
        _, suffix = await seed_branches(mongodb)
        for layer in (
            ReadModelOverlayLayer.for_branch(suffix, "Staging"),
            ReadModelOverlayLayer.for_rehearsal("Staging"),
        ):
            locations[layer] = chronicle_tombstones(None, layer, mongodb)
        branch: Collection[Author] = configured.collection(Author, overlay=overlay)
        assert [a.first_name for a in await branch.find(sort="first_name")] == ["Ada 2", "Cy", "Dee", "Gil"]
    finally:
        await configured.close()
        await drop_branch_tombstones(mongodb)


@pytest.mark.mongodb
async def test_a_collection_of_the_work_reads_through_the_entered_overlay(arc: Arc, mongodb: MongoDB) -> None:
    await seed_branches(mongodb)
    try:
        resolved: Collection[Author] = mongodb.resolve_service(Collection[Author], arc.context())
        assert [a.first_name for a in await resolved.find(sort="first_name")] == ["Ada 2", "Bo", "Cy", "Dee"]
        with enter_read_model_overlay(ReadModelOverlay.for_branch("run-1", None, 10)):
            assert current_read_model_overlay().suffixes == (branch_suffix_for("run-1"),)
            assert [a.first_name for a in await resolved.find(sort="first_name")] == ["Ada", "Bob"]
            observable = await resolved.observe(sort="first_name")
        # An observation keeps the overlay it was started in.
        iterator = observable.subscribe()
        assert [a.first_name for a in await asyncio.wait_for(anext(iterator), 10)] == ["Ada", "Bob"]
        await iterator.aclose()
        assert [a.first_name for a in await resolved.find(sort="first_name")] == ["Ada 2", "Bo", "Cy", "Dee"]
    finally:
        await drop_branch_tombstones(mongodb)
