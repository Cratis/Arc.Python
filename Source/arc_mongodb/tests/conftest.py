# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from cratis_arc import Arc, ArcOptions

from cratis_arc_mongodb import MongoDB
from cratis_arc_mongodb.testing import drop_databases, is_available, mongodb_url, unique_database

TENANT = "acme"


@pytest.fixture
async def mongodb() -> AsyncIterator[MongoDB]:
    """A MongoDB extension on databases of this test alone; skips without a MONGODB_URL that answers."""
    url = mongodb_url()
    if url is None or not is_available(url):
        pytest.skip("MONGODB_URL is not set, or no MongoDB answers there")
    extension = MongoDB(url=url, database=unique_database("arc_mongodb"))
    yield extension
    await drop_databases(extension, tenants=[TENANT])
    await extension.close()


@pytest.fixture
def arc(mongodb: MongoDB) -> Arc:
    """The fixture library on MongoDB."""
    application = Arc(
        "Library",
        packages=["arc_mongodb_fixtures"],
        options=ArcOptions(environment="Development", segments_to_skip=1),
    )
    return application.use(mongodb)
