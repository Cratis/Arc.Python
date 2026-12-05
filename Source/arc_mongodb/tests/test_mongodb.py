# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Against a real MongoDB replica set (MONGODB_URL): storage conventions, tenancy, paging and observation."""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import uuid

import httpx
import pytest
from arc_mongodb_fixtures.authors import Address, Author, AuthorId, Genre, RegisterAuthor
from bson import Binary
from cratis_arc import Arc, QueryContext
from cratis_arc.results import Paging, SortDirection, Sorting
from cratis_arc_mongodb import ChangeStreamsNotSupported, Collection, MongoDB
from cratis_arc_mongodb.testing import drop_databases, is_available, unique_database
from pymongo.errors import DuplicateKeyError

TENANT = "acme"

pytestmark = pytest.mark.mongodb


def author(name: str, genre: Genre = Genre.FICTION) -> Author:
    return Author(id=AuthorId(uuid.uuid4()), first_name=name, genre=genre)


async def test_stores_with_conventions_and_reads_back(mongodb: MongoDB) -> None:
    authors = mongodb.collection(Author)
    ada = Author(
        id=AuthorId(uuid.uuid4()),
        first_name="Ada",
        born=dt.date(1815, 12, 10),
        genre=Genre.POETRY,
        tags=["math"],
        address=Address(street_name="St James's Square"),
    )
    await authors.insert(ada)

    # Matching the subtype 4 binary proves the standard UUID representation.
    raw = await (await authors.get()).find_one({"_id": Binary.from_uuid(ada.id.value)})
    assert authors.name == "author"
    assert raw is not None
    assert raw["firstName"] == "Ada" and raw["genre"] == "poetry"
    assert raw["born"] == dt.datetime(1815, 12, 10, 12, tzinfo=dt.UTC)
    assert raw["address"] == {"streetName": "St James's Square"}
    assert await authors.find_by_id(ada.id) == ada
    assert await authors.find({"born": {"$lt": dt.date(1900, 1, 1)}}) == [ada]
    with pytest.raises(DuplicateKeyError):
        await authors.insert(ada)


async def test_missing_lists_read_as_empty(mongodb: MongoDB) -> None:
    authors = mongodb.collection(Author)
    identifier = uuid.uuid4()
    await (await authors.get()).insert_one({"_id": Binary.from_uuid(identifier), "firstName": "Bo", "extra": 1})
    found = await authors.find_by_id(identifier)
    assert found is not None and found.tags == [] and found.first_name == "Bo"


async def test_update_replace_upsert_delete(mongodb: MongoDB) -> None:
    authors = mongodb.collection(Author)
    bo = author("Bo")
    assert not await authors.replace(bo)
    await authors.upsert(bo)
    assert await authors.update(bo.id, {"$set": {"first_name": "Bob"}, "$push": {"tags": "x"}})
    assert (await authors.find_by_id(bo.id)) == bo.model_copy(update={"first_name": "Bob", "tags": ["x"]})
    assert await authors.delete(bo.id)
    assert await authors.count() == 0


async def test_tenant_selects_database(arc: Arc, mongodb: MongoDB) -> None:
    await arc.execute(RegisterAuthor(first_name="Ada"), arc.context())
    result = await arc.execute(RegisterAuthor(first_name="Ada"), arc.context(tenant_id=TENANT))
    assert result.is_success, result

    default_db = await mongodb.database_for(None).name()
    tenant_db = await mongodb.database_for(TENANT).name()
    assert tenant_db == f"{default_db}+{TENANT}"
    assert await mongodb.collection(Author, TENANT).count() == 1
    duplicate = await arc.execute(RegisterAuthor(first_name="Ada"), arc.context(tenant_id=TENANT))
    assert not duplicate.is_success


async def test_query_pages_and_sorts_in_mongodb(arc: Arc, mongodb: MongoDB) -> None:
    await mongodb.collection(Author).insert_many([author(n) for n in ["Cy", "Ada", "Bo", "Di"]])
    context = arc.context(
        query=QueryContext(paging=Paging(page=0, page_size=2), sorting=Sorting("firstName", SortDirection.DESCENDING))
    )
    result = await arc.perform("ArcMongodbFixtures.Authors.Author.AllAuthors", context)
    assert [a.first_name for a in result.data] == ["Di", "Cy"]
    assert result.paging.total_items == 4

    result = await arc.perform("ArcMongodbFixtures.Authors.Author.ByGenre", arc.context(), genre="fiction")
    assert [a.first_name for a in result.data] == ["Ada", "Bo", "Cy", "Di"]


async def test_observe_follows_changes_and_stops(arc: Arc, mongodb: MongoDB) -> None:
    authors: Collection[Author] = mongodb.collection(Author)
    await authors.insert(author("Bo"))
    observable = await authors.observe(sort="first_name")
    assert [a.first_name for a in observable.current()] == ["Bo"]

    iterator = observable.subscribe()
    first = await asyncio.wait_for(anext(iterator), 5)
    assert [a.first_name for a in first] == ["Bo"]
    await authors.insert(author("Ada"))
    second = await asyncio.wait_for(anext(iterator), 10)
    assert [a.first_name for a in second] == ["Ada", "Bo"]

    # Another tenant's change is not seen.
    await mongodb.collection(Author, TENANT).insert(author("Cy"))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(anext(iterator), 1.5)

    await iterator.aclose()
    assert not observable.started
    assert mongodb._watchers == {}


async def test_observable_query_over_http(arc: Arc, mongodb: MongoDB) -> None:
    await mongodb.collection(Author).insert(author("Ada"))
    transport = httpx.ASGITransport(app=arc.asgi())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/authors/observe-authors")
        assert response.status_code == 200, response.text
        assert [a["firstName"] for a in response.json()["data"]] == ["Ada"]
        registered = await client.post("/api/authors/register-author", json={"firstName": "Bo"})
        assert registered.status_code == 200, registered.text
        listed = await client.get("/api/authors/all-authors?sortBy=firstName&sortDirection=desc&page=0&pageSize=1")
        body = listed.json()
        assert [a["firstName"] for a in body["data"]] == ["Bo"]
        assert body["paging"]["totalItems"] == 2
    assert mongodb._watchers == {}


async def test_standalone_server_fails_clearly_or_polls() -> None:
    url = os.environ.get("MONGODB_STANDALONE_URL")
    if not url or not is_available(url):
        pytest.skip("MONGODB_STANDALONE_URL (a server that is not a replica set) is not set")
    failing = MongoDB(url=url, database=unique_database("arc_mongodb"))
    with pytest.raises(ChangeStreamsNotSupported, match="replica set"):
        await failing.collection(Author).observe()
    await failing.close()

    polling = MongoDB(url=url, database=unique_database("arc_mongodb"), poll_interval=0.1)
    authors = polling.collection(Author)
    observable = await authors.observe()
    iterator = observable.subscribe()
    assert await asyncio.wait_for(anext(iterator), 5) == []
    await authors.insert(author("Ada"))
    assert [a.first_name for a in await asyncio.wait_for(anext(iterator), 5)] == ["Ada"]
    await iterator.aclose()
    await drop_databases(polling)
    await polling.close()
