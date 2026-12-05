# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Helpers for testing code that uses MongoDB against a real server.

Give every test run databases of its own and drop them afterwards::

    @pytest.fixture
    async def mongodb():
        url = mongodb_url()
        if not url or not is_available(url):
            pytest.skip("MONGODB_URL is not set or nothing answers there")
        extension = MongoDB(url=url, database=unique_database("library"))
        yield extension
        await drop_databases(extension, tenants=["acme"])
        await extension.close()

Observable queries need a replica set: a single ``mongod --replSet rs0`` after ``rs.initiate()`` is enough.
"""

from __future__ import annotations

import os
import secrets
import socket
from collections.abc import Iterable

from pymongo.uri_parser import parse_uri

from .extension import MongoDB

__all__ = ["drop_databases", "is_available", "mongodb_url", "unique_database"]


def mongodb_url() -> str | None:
    """The ``MONGODB_URL`` environment variable, or ``None``."""
    return os.environ.get("MONGODB_URL") or None


def unique_database(prefix: str) -> str:
    """A database name unique to this test run: ``<prefix>_<random>``."""
    return f"{prefix}_{secrets.token_hex(4)}"


def is_available(url: str, timeout: float = 0.5) -> bool:
    """Whether something answers on the first host of ``url``, for skipping tests when nothing runs."""
    try:
        host, port = parse_uri(url)["nodelist"][0]
    except Exception:  # noqa: BLE001
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


async def drop_databases(mongodb: MongoDB, tenants: Iterable[str] = ()) -> None:
    """Drop the database of the default tenant and of ``tenants``, as resolved for ``mongodb``."""
    for tenant in [None, *tenants]:
        connection = await mongodb.connections.connect(tenant)
        await connection.client.drop_database(connection.database)
