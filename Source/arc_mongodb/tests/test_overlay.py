# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Reading read models in a rehearsal: the rehearsal's on top of production's, less what it removed."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from arc_mongodb_fixtures.authors import Author, AuthorId, Genre
from bson import Binary
from cratis_arc import Arc, QueryContext
from cratis_arc.rehearsals import REHEARSAL_HEADER
from cratis_arc.results import Paging, Sorting
from cratis_arc_mongodb import Collection, MongoDB
from cratis_arc_mongodb.codec import to_document
from cratis_arc_mongodb.overlay import (
    LAYER_FIELD,
    ReadModelOverlay,
    TombstoneLocation,
    chronicle_tombstones,
    overlay_ids,
    overlay_stages,
)

# -- the pipeline ---------------------------------------------------------------------------------------------------


def test_the_stages_hide_what_the_rehearsal_removed_and_prefer_its_documents() -> None:
    stages = overlay_stages("authors", ReadModelOverlay("staging"), ["a", "a", 1])
    assert stages == [
        {"$match": {"_id": {"$nin": ["a", 1]}}},
        {"$set": {LAYER_FIELD: 1}},
        {"$unionWith": {"coll": "authors~staging", "pipeline": [{"$set": {LAYER_FIELD: 0}}]}},
        {"$sort": {"_id": 1, LAYER_FIELD: 1}},
        {"$group": {"_id": "$_id", "__cratisOverlayDocument": {"$first": "$$ROOT"}}},
        {"$replaceWith": "$__cratisOverlayDocument"},
        {"$unset": LAYER_FIELD},
    ]
    assert overlay_stages("authors", ReadModelOverlay("staging"), [])[0] == {"$set": {LAYER_FIELD: 1}}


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
