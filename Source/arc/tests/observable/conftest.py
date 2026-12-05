# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from cratis_arc import Arc, ArcOptions
from cratis_arc.hosting import ArcHost

from .fixtures.books import catalog

PREFIX = "Tests.Observable.Fixtures.Books.Catalog.Book."
ROUTE = "/api/books/catalog/"


def principal(user_id: str = "u1", roles: tuple[str, ...] = ()) -> dict[str, str]:
    payload = {
        "identityProvider": "aad",
        "userId": user_id,
        "userDetails": user_id,
        "userRoles": list(roles),
        "claims": [],
    }
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


def book(id: str, title: str) -> dict[str, str]:
    return {"id": id, "title": title}


HostFactory = Callable[..., ArcHost]


@pytest.fixture
def make_host() -> HostFactory:
    catalog.reset()

    def make(**options: object) -> ArcHost:
        settings: dict[str, object] = {
            "environment": "Development",
            "segments_to_skip": 3,
            "observable_keep_alive_ms": 0,
        }
        settings.update(options)
        arc = Arc("Library", packages=["tests.observable.fixtures"], options=ArcOptions(**settings))  # type: ignore[arg-type]
        return ArcHost(arc)

    return make


@pytest.fixture
async def host(make_host: HostFactory) -> AsyncIterator[ArcHost]:
    created = make_host()
    yield created
    await created.observables.close()


@pytest.fixture
async def client(host: ArcHost) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as created:
        yield created
