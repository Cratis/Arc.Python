# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixtures for the specifications of the Library sample.

Commands run through the real Arc pipeline against Chronicle's in-memory fakes (``cratis_arc_chronicle.testing``),
so no kernel is needed. Queries read MongoDB: those specifications run against ``MONGODB_URL`` (a replica set, for the
observable queries) on databases of their own, and are skipped when it is not set or nothing answers there.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from cratis_arc import Arc
from cratis_arc.testing import Scenario, user
from cratis_arc_chronicle import Chronicle
from cratis_arc_chronicle.testing import CommandScenario, FakeEventStores
from cratis_arc_mongodb import MongoDB
from cratis_arc_mongodb.testing import drop_databases, is_available, mongodb_url, unique_database

from features.authors.registration.register_author import AuthorRegistered
from main import create_app

LIBRARIAN = user("ada", "Ada", roles=["Librarian"])
PLUS_MEMBER = user("grace", "Grace")
MEMBER = user("bob", "Bob")


@pytest.fixture
def event_stores() -> FakeEventStores:
    """In-memory event stores holding the constraint Chronicle enforces on append."""
    stores = FakeEventStores()
    stores.unique("unique-author-name", AuthorRegistered, "name", ignore_casing=True)
    return stores


@pytest.fixture
def arc(event_stores: FakeEventStores) -> Arc:
    """The Library on fake event stores; the MongoDB extension is configured but not connected."""
    return create_app(chronicle=Chronicle(event_stores=event_stores))


@pytest.fixture
def librarian(arc: Arc) -> CommandScenario:
    return CommandScenario(arc, principal=LIBRARIAN)


@pytest.fixture
def plus_member(arc: Arc) -> CommandScenario:
    return CommandScenario(arc, principal=PLUS_MEMBER)


@pytest.fixture
def member(arc: Arc) -> CommandScenario:
    return CommandScenario(arc, principal=MEMBER)


@pytest.fixture
async def mongodb() -> AsyncIterator[MongoDB]:
    """A MongoDB extension on a database of this specification alone; skips without a MONGODB_URL that answers."""
    url = mongodb_url()
    if url is None or not is_available(url):
        pytest.skip("MONGODB_URL is not set, or no MongoDB answers there")
    extension = MongoDB(url=url, database=unique_database("library"))
    yield extension
    await drop_databases(extension)
    await extension.close()


@pytest.fixture
def reader(mongodb: MongoDB, event_stores: FakeEventStores) -> Scenario:
    """Runs the queries over the read models in ``mongodb``, which a specification writes as Chronicle would."""
    return Scenario(create_app(chronicle=Chronicle(event_stores=event_stores), mongodb=mongodb))
