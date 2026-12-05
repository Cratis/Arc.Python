# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixtures for the specifications of the Showcase sample.

Every specification gets a fresh application with empty in-memory stores and without its background clocks. The
MongoDB specifications run against ``MONGODB_URL`` (a replica set, for change streams) on databases of their own, and
are skipped when it is not set or nothing answers there.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from cratis_arc import DEFAULT_TENANT, Arc
from cratis_arc.testing import Scenario
from cratis_arc_mongodb import MongoDB
from cratis_arc_mongodb.testing import drop_databases, is_available, mongodb_url, unique_database

from main import TENANTS, create_app


@pytest.fixture
def arc() -> Arc:
    """The Showcase without clocks; its MongoDB extension is configured but not connected."""
    return create_app(run_clocks=False)


@pytest.fixture
def scenario(arc: Arc) -> Scenario:
    """Runs commands and queries as an anonymous caller in the default tenant."""
    return Scenario(arc)


@pytest.fixture
def service(scenario: Scenario) -> Callable[[type], Any]:
    """Resolves a singleton service of the application, such as a store or a clock."""
    return lambda kind: scenario.arc.services.resolve(kind, scenario.context())


@pytest.fixture
async def mongodb() -> AsyncIterator[MongoDB]:
    """A MongoDB extension on databases of this specification alone; skips without a MONGODB_URL that answers."""
    url = mongodb_url()
    if url is None or not is_available(url):
        pytest.skip("MONGODB_URL is not set, or no MongoDB answers there")
    extension = MongoDB(url=url, database=unique_database("showcase"))
    yield extension
    await drop_databases(extension, tenants=[tenant.id for tenant in TENANTS if tenant.id != DEFAULT_TENANT])
    await extension.close()


@pytest.fixture
def mongo_scenario(mongodb: MongoDB) -> Scenario:
    """Runs commands and queries of an application on ``mongodb``."""
    return Scenario(create_app(mongodb=mongodb, run_clocks=False))
