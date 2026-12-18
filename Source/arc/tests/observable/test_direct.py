# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

import asyncio

import httpx
from cratis_arc.hosting import ArcHost

from .conftest import ROUTE, book
from .driver import SseStream, WebSocketSession
from .fixtures.books.catalog import Book, State


async def test_snapshot_is_200_with_the_current_value(client: httpx.AsyncClient) -> None:
    State.books.next([Book(id="1", title="Dune")])
    response = await client.get(ROUTE + "all-books")
    assert response.status_code == 200 and response.json()["data"] == [book("1", "Dune")]


async def test_snapshot_of_a_stream_without_a_value_is_202_with_a_hint(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "pending-books")
    body = response.json()
    assert response.status_code == 202
    assert body["isReady"] is False and body["hasExceptions"] is False and "data" not in body
    assert "'waitForFirstResult=true'" in body["notReadyHint"]
    assert "'waitForFirstResultTimeout=<seconds>'" in body["notReadyHint"]
    assert "30-second default" in body["notReadyHint"]


async def test_wait_for_first_result_returns_the_first_value_without_a_hint(client: httpx.AsyncClient) -> None:
    request = asyncio.ensure_future(client.get(ROUTE + "pending-books?waitForFirstResult=true"))
    await asyncio.sleep(0.05)
    State.pending.next([Book(id="1", title="Late")])
    response = await request
    body = response.json()
    assert response.status_code == 200 and body["data"] == [book("1", "Late")]
    assert "notReadyHint" not in body


async def test_wait_for_first_result_times_out_with_408(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "pending-books?WAITFORFIRSTRESULT=true&waitForFirstResultTimeout=0.05")
    assert response.status_code == 408
    assert response.json()["isReady"] is False and response.json()["exceptionMessages"]


async def test_wait_for_a_stream_that_completes_empty_is_500(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "empty-books?waitForFirstResult=true")
    assert response.status_code == 500


async def test_wait_parameters_are_not_query_arguments(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "books-titled?title=x&waitForFirstResult=true&waitForFirstResultTimeout=1")
    assert response.status_code == 200


async def test_direct_sse_streams_each_emission(host: ArcHost) -> None:
    State.books.next([Book(id="1", title="Dune")])
    stream = await SseStream(host, ROUTE + "all-books").open()
    first = await stream.next()
    assert stream.response_headers["content-type"].startswith("text/event-stream")
    # A declared length would make an ASGI server (uvicorn) end the stream before its first frame.
    assert "content-length" not in stream.response_headers
    assert first["data"] == [book("1", "Dune")] and first["isSuccess"] is True and "changeSet" not in first
    assert stream.raw.startswith(b'data: {"correlationId"') and stream.raw.endswith(b"\n\n")
    State.books.next([])
    assert (await stream.next())["data"] == []
    await stream.close()


async def test_direct_sse_closes_the_stream_when_the_client_leaves(host: ArcHost) -> None:
    stream = await SseStream(host, ROUTE + "tracked-books").open()
    await stream.next()
    await stream.close()
    assert State.closed == ["tracked"]


async def test_direct_sse_ends_on_shutdown(host: ArcHost) -> None:
    stream = await SseStream(host, ROUTE + "tracked-books").open()
    await stream.next()
    await host.observables.close()
    assert await stream.next() is None
    assert State.closed == ["tracked"]


async def test_direct_sse_reports_a_failing_stream(host: ArcHost) -> None:
    stream = await SseStream(host, ROUTE + "failing-books").open()
    await stream.next()
    failure = await stream.next()
    assert failure["hasExceptions"] is True and failure["exceptionMessages"] == ["the source broke"]
    assert await stream.next() is None


async def test_direct_websocket_sends_data_envelopes_and_answers_pings(host: ArcHost) -> None:
    State.books.next([Book(id="1", title="Dune")])
    socket = await WebSocketSession(host, ROUTE + "all-books").open()
    first = await socket.receive()
    assert first is not None and first["type"] == "Data" and first["data"]["data"] == [book("1", "Dune")]
    await socket.send_json({"type": "Ping", "timestamp": 1700000000000})
    assert await socket.receive() == {"type": "Pong", "timestamp": 1700000000000}
    State.books.next([])
    second = await socket.receive()
    assert second is not None and second["type"] == "Data" and second["data"]["data"] == []
    await socket.close()


async def test_direct_websocket_passes_arguments_and_reports_validation(host: ArcHost) -> None:
    socket = await WebSocketSession(host, ROUTE + "books-titled").open()
    message = await socket.receive()
    assert message is not None and message["data"]["isValid"] is False
    assert await socket.receive() is None
    socket = await WebSocketSession(host, ROUTE + "books-titled", query={"title": "x"}).open()
    message = await socket.receive()
    assert message is not None and message["data"]["isSuccess"] is True
    await socket.close()


async def test_direct_websocket_closes_the_stream_on_disconnect(host: ArcHost) -> None:
    socket = await WebSocketSession(host, ROUTE + "tracked-books").open()
    await socket.receive()
    await socket.close()
    assert State.closed == ["tracked"]
