# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from cratis_arc.hosting import ArcHost

from .conftest import PREFIX, book, principal
from .driver import SseStream
from .fixtures.books.catalog import Book, State

HUB = "/.cratis/queries/sse"
SUBSCRIBE = HUB + "/subscribe"
UNSUBSCRIBE = HUB + "/unsubscribe"


@pytest.fixture
async def stream(host: ArcHost) -> AsyncIterator[SseStream]:
    opened = await SseStream(host, HUB, headers=principal("u1")).open()
    yield opened
    if opened.task is not None and not opened.task.done():
        await opened.close()


async def connection_of(stream: SseStream) -> str:
    connected = await stream.next()
    assert connected["type"] == "Connected"
    return str(connected["payload"])


def body(connection_id: str, query_id: str, name: str, revision: int | None = 1, **request: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "connectionId": connection_id,
        "queryId": query_id,
        "request": {"queryName": PREFIX + name, **request},
    }
    if revision is not None:
        payload["revision"] = revision
    return payload


async def test_stream_opens_with_connected_in_exact_sse_frames(make_host: Any) -> None:
    host = make_host(observable_keep_alive_ms=7_000)
    stream = await SseStream(host, HUB).open()
    connected = await stream.next()
    assert stream.status == 200
    assert stream.response_headers["content-type"].startswith("text/event-stream")
    assert stream.response_headers["cache-control"] == "no-cache"
    assert connected["type"] == "Connected" and connected["keepAliveIntervalMs"] == 7_000
    assert connected["supportsSubscriptionRevisions"] is True
    assert "supportsSingleRequestSubscribe" not in connected
    assert stream.raw.startswith(b"data: {") and stream.raw.endswith(b"}\n\n") and stream.raw.count(b"\n") == 2
    await stream.close()


async def test_subscribe_and_unsubscribe_over_post(client: httpx.AsyncClient, stream: SseStream) -> None:
    connection_id = await connection_of(stream)
    State.books.next([Book(id="1", title="Dune")])
    response = await client.post(
        SUBSCRIBE, json=body(connection_id, "q1", "AllBooks", transferMode="delta"), headers=principal("u1")
    )
    assert response.status_code == 200
    first = await stream.next()
    assert first["type"] == "QueryResult" and first["queryId"] == "q1" and first["revision"] == 1
    assert first["payload"]["data"] == [book("1", "Dune")]
    State.books.next([])
    second = await stream.next()
    assert second["payload"]["changeSet"]["removed"] == [book("1", "Dune")]

    response = await client.post(
        UNSUBSCRIBE, json={"connectionId": connection_id, "queryId": "q1", "revision": 1}, headers=principal("u1")
    )
    assert response.status_code == 200
    State.books.next([Book(id="2", title="Emma")])
    assert await stream.nothing_within()


async def test_duplicate_subscribe_is_idempotent(client: httpx.AsyncClient, stream: SseStream) -> None:
    connection_id = await connection_of(stream)
    for _ in range(2):
        response = await client.post(SUBSCRIBE, json=body(connection_id, "q1", "AllBooks"), headers=principal("u1"))
        assert response.status_code == 200
    assert (await stream.next())["type"] == "QueryResult"
    assert await stream.nothing_within()


async def test_unknown_connection_is_404(client: httpx.AsyncClient) -> None:
    assert (await client.post(SUBSCRIBE, json=body("nope", "q1", "AllBooks"))).status_code == 404
    unsubscribe = {"connectionId": "nope", "queryId": "q1"}
    assert (await client.post(UNSUBSCRIBE, json=unsubscribe)).status_code == 404


@pytest.mark.parametrize("caller", [principal("someone-else"), {}])
async def test_a_connection_of_another_caller_is_404(
    client: httpx.AsyncClient, stream: SseStream, caller: dict[str, str]
) -> None:
    connection_id = await connection_of(stream)
    assert (await client.post(SUBSCRIBE, json=body(connection_id, "q1", "AllBooks"), headers=caller)).status_code == 404
    unsubscribe = {"connectionId": connection_id, "queryId": "q1"}
    assert (await client.post(UNSUBSCRIBE, json=unsubscribe, headers=caller)).status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"queryId": "q1", "request": {"queryName": "x"}},
        {"connectionId": "c", "request": {"queryName": "x"}},
        {"connectionId": "c", "queryId": "q1"},
        {"connectionId": "c", "queryId": "q1", "request": {"queryName": "x"}, "revision": 0},
        [],
    ],
)
async def test_malformed_subscribe_is_400(client: httpx.AsyncClient, payload: Any) -> None:
    assert (await client.post(SUBSCRIBE, json=payload)).status_code == 400


async def test_unauthorized_subscription_is_401_with_an_unauthorized_message(
    client: httpx.AsyncClient, stream: SseStream
) -> None:
    connection_id = await connection_of(stream)
    response = await client.post(SUBSCRIBE, json=body(connection_id, "q1", "RestrictedBooks"), headers=principal("u1"))
    assert response.status_code == 401
    assert await stream.next() == {"type": "Unauthorized", "queryId": "q1", "revision": 1}


async def test_closing_the_stream_ends_its_subscriptions(client: httpx.AsyncClient, stream: SseStream) -> None:
    connection_id = await connection_of(stream)
    await client.post(SUBSCRIBE, json=body(connection_id, "q1", "TrackedBooks"), headers=principal("u1"))
    await stream.next()
    await stream.close()
    assert State.closed == ["tracked"]
    assert (
        await client.post(SUBSCRIBE, json=body(connection_id, "q2", "AllBooks"), headers=principal("u1"))
    ).status_code == 404


async def test_shutdown_ends_the_stream(host: ArcHost, client: httpx.AsyncClient, stream: SseStream) -> None:
    connection_id = await connection_of(stream)
    await client.post(SUBSCRIBE, json=body(connection_id, "q1", "TrackedBooks"), headers=principal("u1"))
    await stream.next()
    await host.observables.close()
    assert await stream.next() is None and stream.ended
    assert State.closed == ["tracked"]


async def test_keep_alive_pings(make_host: Any) -> None:
    stream = await SseStream(make_host(observable_keep_alive_ms=30), HUB).open()
    await stream.next()
    ping = await stream.next()
    assert ping["type"] == "Ping" and isinstance(ping["timestamp"], int)
    await stream.close()
