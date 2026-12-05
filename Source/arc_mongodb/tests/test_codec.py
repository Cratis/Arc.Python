# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Storage conventions and naming, without a server."""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from dataclasses import dataclass, field

import pytest
from arc_mongodb_fixtures.authors import Address, Author, AuthorId, Genre
from bson import Binary, Decimal128, ObjectId
from cratis_arc.results import SortDirection
from cratis_arc_mongodb import document
from cratis_arc_mongodb.codec import (
    format_timespan,
    from_document,
    parse_timespan,
    to_document,
    translate_filter,
    translate_sort,
    translate_update,
)
from cratis_arc_mongodb.naming import naming_policy

CAMEL = naming_policy("camel_case")


@document(collection="shelves", id="code")
@dataclass
class Shelf:
    code: str
    opened_at: dt.time
    loan_period: dt.timedelta
    price: decimal.Decimal
    books: list[str] = field(default_factory=list)


def test_naming_policies() -> None:
    assert CAMEL.property_name("display_name") == "displayName"
    assert CAMEL.collection_name(Author) == "author"
    assert naming_policy("snake_case").collection_name(Shelf) == "shelf"
    assert naming_policy("as_declared").collection_name(Author) == "Author"
    with pytest.raises(ValueError, match="Unknown naming policy"):
        naming_policy("kebab")  # type: ignore[arg-type]


def test_model_round_trip_with_conventions() -> None:
    author = Author(
        id=AuthorId(uuid.UUID("6c2a8c0e-0d3b-4b7e-9f0e-6a3f1c2b4d5e")),
        first_name="Ada",
        born=dt.date(1815, 12, 10),
        genre=Genre.POETRY,
        tags=["math"],
        address=Address(street_name="Square"),
    )
    stored = to_document(author, CAMEL)
    assert stored == {
        "_id": Binary(uuid.UUID("6c2a8c0e-0d3b-4b7e-9f0e-6a3f1c2b4d5e").bytes, 4),
        "firstName": "Ada",
        "born": dt.datetime(1815, 12, 10, 12, tzinfo=dt.UTC),
        "genre": "poetry",
        "tags": ["math"],
        "address": {"streetName": "Square"},
    }
    assert from_document(Author, {**stored, "unknown": 1}, CAMEL) == author


def test_dataclass_round_trip_with_declared_id_time_timespan_and_decimal() -> None:
    shelf = Shelf("A1", dt.time(9, 30), dt.timedelta(days=14, seconds=1, microseconds=500), decimal.Decimal("1.25"))
    stored = to_document(shelf, CAMEL)
    assert stored["_id"] == "A1"
    assert stored["openedAt"] == dt.datetime(1970, 1, 1, 9, 30, tzinfo=dt.UTC)
    assert stored["loanPeriod"] == "14.00:00:01.0005000"
    assert stored["price"] == Decimal128("1.25")
    stored.pop("books")
    assert from_document(Shelf, stored, CAMEL) == shelf


def test_timespan_matches_dotnet_constant_format() -> None:
    assert format_timespan(dt.timedelta(hours=1, minutes=2, seconds=3)) == "01:02:03"
    assert format_timespan(-dt.timedelta(minutes=1)) == "-00:01:00"
    assert parse_timespan("1.02:03:04.5") == dt.timedelta(days=1, hours=2, minutes=3, seconds=4, microseconds=500_000)
    assert parse_timespan("-00:01:00") == -dt.timedelta(minutes=1)


def test_object_id_reads_as_string() -> None:
    identifier = ObjectId()
    assert from_document(
        Shelf,
        {"_id": identifier, "openedAt": dt.datetime(1970, 1, 1), "loanPeriod": "00:00:00", "price": Decimal128("0")},
        CAMEL,
    ).code == str(identifier)


def test_filter_translates_names_and_values() -> None:
    author_id = AuthorId(uuid.uuid4())
    translated = translate_filter(
        Author,
        {
            "id": author_id,
            "first_name": {"$in": ["Ada", "Bo"]},
            "address.street_name": "Square",
            "$or": [{"genre": Genre.POETRY}, {"born": {"$gt": dt.date(1900, 1, 1)}}],
            "$text": {"$search": "x"},
            "rawStored": 1,
        },
        CAMEL,
    )
    assert translated == {
        "_id": Binary(author_id.value.bytes, 4),
        "firstName": {"$in": ["Ada", "Bo"]},
        "address.streetName": "Square",
        "$or": [{"genre": "poetry"}, {"born": {"$gt": dt.datetime(1900, 1, 1, 12, tzinfo=dt.UTC)}}],
        "$text": {"$search": "x"},
        "rawStored": 1,
    }


def test_sort_and_update_translation() -> None:
    assert translate_sort(Author, "-first_name", CAMEL) == [("firstName", -1)]
    assert translate_sort(Author, [("firstName", SortDirection.DESCENDING), "born"], CAMEL) == [
        ("firstName", -1),
        ("born", 1),
    ]
    assert translate_sort(Author, {"id": "asc"}, CAMEL) == [("_id", 1)]
    assert translate_update(Author, {"$set": {"first_name": "Bo", "genre": Genre.POETRY}}, CAMEL) == {
        "$set": {"firstName": "Bo", "genre": "poetry"}
    }
    with pytest.raises(ValueError, match="not an update operator"):
        translate_update(Author, {"first_name": "Bo"}, CAMEL)
