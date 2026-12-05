# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from cratis_arc.hosting import ArcHost
from cratis_arc.hosting.hubs import MAX_REVISION

from .conftest import PREFIX, HostFactory, book, principal
from .driver import WebSocketSession
from .fixtures.books.catalog import Book, State

HUB = "/.cratis/queries/ws"


@pytest.fixture
async def hub(host: ArcHost) -> AsyncIterator[WebSocketSession]:
    session = await WebSocketSession(host, HUB).open()
    connected = await session.receive()
    assert connected is not None and connected["type"] == "Connected"
    yield session
    if session.task is not None and not session.task.done():
        await session.close()


def subscribe(query_id: str, name: str, revision: int | None = None, **request: Any) -> dict[str, Any]:
    message: dict[str, Any] = {
        "type": "Subscribe",
        "queryId": query_id,
        "payload": {"queryName": PREFIX + name, **request},
    }
    if revision is not None:
        message["revision"] = revision
    return message


async def test_connection_opens_with_connected(make_host: HostFactory) -> None:
    host = make_host(observable_keep_alive_ms=12_000)
    session = await WebSocketSession(host, HUB).open()
    connected = await session.receive()
    assert connected is not None
    assert connected["type"] == "Connected"
    assert isinstance(connected["payload"], str) and connected["payload"]
    assert connected["keepAliveIntervalMs"] == 12_000
    assert connected["supportsSubscriptionRevisions"] is True
    await session.close()


async def test_subscription_results_echo_query_id_and_revision(hub: WebSocketSession) -> None:
    State.books.next([Book(id="1", title="Dune")])
    await hub.send_json(subscribe("q1", "AllBooks", 1, transferMode="full"))
    first = await hub.receive_type("QueryResult")
    assert first["queryId"] == "q1" and first["revision"] == 1
    assert first["payload"]["data"] == [book("1", "Dune")]
    assert first["payload"]["isSuccess"] is True
    State.books.next([Book(id="1", title="Dune"), Book(id="2", title="Emma")])
    second = await hub.receive_type("QueryResult")
    assert second["payload"]["data"] == [book("1", "Dune"), book("2", "Emma")]
    assert "changeSet" not in second["payload"]


async def test_query_name_is_matched_case_insensitively(hub: WebSocketSession) -> None:
    await hub.send_json({"type": "Subscribe", "queryId": "q", "payload": {"queryName": (PREFIX + "AllBooks").lower()}})
    assert (await hub.receive_type("QueryResult"))["payload"]["isSuccess"] is True


async def test_revision_less_results_carry_no_revision(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "AllBooks"))
    assert "revision" not in await hub.receive_type("QueryResult")


async def test_delta_sends_snapshot_then_change_sets(hub: WebSocketSession) -> None:
    State.books.next([Book(id="1", title="Dune")])
    await hub.send_json(subscribe("q1", "AllBooks", 1, transferMode="DELTA"))
    first = (await hub.receive_type("QueryResult"))["payload"]
    assert first["data"] == [book("1", "Dune")] and "changeSet" not in first
    State.books.next([Book(id="1", title="Dune II"), Book(id="2", title="Emma")])
    second = (await hub.receive_type("QueryResult"))["payload"]
    assert "data" not in second
    assert second["changeSet"] == {"added": [book("2", "Emma")], "replaced": [book("1", "Dune II")], "removed": []}


async def test_unknown_transfer_mode_sends_snapshot_and_change_set(hub: WebSocketSession) -> None:
    State.books.next([Book(id="1", title="Dune")])
    await hub.send_json(subscribe("q1", "AllBooks", 1, transferMode="sideways"))
    first = (await hub.receive_type("QueryResult"))["payload"]
    assert first["data"] == [book("1", "Dune")] and first["changeSet"]["added"] == [book("1", "Dune")]


async def test_paging_and_sorting_apply_to_each_emission(hub: WebSocketSession) -> None:
    State.books.next([Book(id="1", title="B"), Book(id="2", title="C"), Book(id="3", title="A")])
    await hub.send_json(subscribe("q1", "AllBooks", 1, page=0, pageSize=2, sortBy="title", sortDirection="desc"))
    payload = (await hub.receive_type("QueryResult"))["payload"]
    assert [b["title"] for b in payload["data"]] == ["C", "B"]
    assert payload["paging"] == {"page": 0, "size": 2, "totalItems": 3, "totalPages": 2}


async def test_duplicate_and_stale_subscribes_are_ignored(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "AllBooks", 2))
    assert (await hub.receive_type("QueryResult"))["revision"] == 2
    await hub.send_json(subscribe("q1", "AllBooks", 2))
    await hub.send_json(subscribe("q1", "AllBooks", 1))
    await hub.send_json(subscribe("q1", "AllBooks"))
    assert await hub.nothing_within()
    await hub.send_json(subscribe("q1", "AllBooks", 3))
    assert (await hub.receive_type("QueryResult"))["revision"] == 3


async def test_unsubscribe_tombstone_wins_over_a_delayed_subscribe(hub: WebSocketSession) -> None:
    await hub.send_json({"type": "Unsubscribe", "queryId": "q1", "revision": 5})
    await hub.send_json(subscribe("q1", "AllBooks", 5))
    await hub.send_json(subscribe("q1", "AllBooks", 4))
    assert await hub.nothing_within()
    await hub.send_json(subscribe("q1", "AllBooks", 6))
    assert (await hub.receive_type("QueryResult"))["revision"] == 6


@pytest.mark.parametrize("revision", [0, -1, MAX_REVISION + 1, 1.5, True, "1"])
async def test_invalid_revisions_are_ignored(hub: WebSocketSession, revision: Any) -> None:
    await hub.send_json({**subscribe("q1", "AllBooks"), "revision": revision})
    assert await hub.nothing_within()


async def test_largest_safe_revision_is_accepted(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "AllBooks", MAX_REVISION))
    assert (await hub.receive_type("QueryResult"))["revision"] == MAX_REVISION


async def test_unauthorized_subscription_does_not_disturb_others(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("open", "AllBooks", 1))
    await hub.receive_type("QueryResult")
    await hub.send_json(subscribe("closed", "RestrictedBooks", 1))
    assert await hub.receive_type("Unauthorized") == {"type": "Unauthorized", "queryId": "closed", "revision": 1}
    State.books.next([Book(id="9", title="Still here")])
    result = await hub.receive_type("QueryResult")
    assert result["queryId"] == "open" and result["payload"]["data"] == [book("9", "Still here")]


async def test_authorized_subscription_with_role(make_host: HostFactory) -> None:
    host = make_host()
    session = await WebSocketSession(host, HUB, headers=principal(roles=("Librarian",))).open()
    await session.receive_type("Connected")
    await session.send_json(subscribe("q", "RestrictedBooks", 1))
    assert (await session.receive_type("QueryResult"))["payload"]["isAuthorized"] is True
    await session.close()


async def test_invalid_arguments_end_the_subscription_with_a_validation_result(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "BooksTitled", 1))
    payload = (await hub.receive_type("QueryResult"))["payload"]
    assert payload["isValid"] is False and payload["validationResults"][0]["members"] == ["title"]


async def test_arguments_are_passed_to_the_query(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "BooksTitled", 1, arguments={"title": "Dune"}))
    assert (await hub.receive_type("QueryResult"))["payload"]["isValid"] is True


async def test_an_unknown_name_falls_back_to_the_route(hub: WebSocketSession) -> None:
    State.books.next([Book(id="1", title="Dune")])
    request = {"queryName": "ObserveAllBooks", "route": "/API/books/catalog/all-books/"}
    await hub.send_json({"type": "Subscribe", "queryId": "q1", "revision": 1, "payload": request})
    assert (await hub.receive_type("QueryResult"))["payload"]["data"] == [book("1", "Dune")]


async def test_unknown_query_is_an_error(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "Nope", 1))
    error = await hub.receive_type("Error")
    assert error["queryId"] == "q1" and error["revision"] == 1 and "Nope" in error["payload"]


async def test_a_failing_stream_reports_an_error(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "FailingBooks", 1))
    await hub.receive_type("QueryResult")
    error = await hub.receive_type("Error")
    assert error["queryId"] == "q1" and error["payload"] == "the source broke"


async def test_a_plain_query_answers_once(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "BookList", 1))
    assert (await hub.receive_type("QueryResult"))["payload"]["data"] == [book("1", "Snapshot")]
    assert await hub.nothing_within()


async def test_ping_is_answered_with_the_echoed_timestamp(hub: WebSocketSession) -> None:
    await hub.send_json({"type": "Ping", "timestamp": 1234})
    assert await hub.receive_type("Pong") == {"type": "Pong", "timestamp": 1234}


async def test_server_sends_keep_alive_pings(make_host: HostFactory) -> None:
    host = make_host(observable_keep_alive_ms=30)
    session = await WebSocketSession(host, HUB).open()
    await session.receive()
    ping = await session.receive()
    assert ping is not None and ping["type"] == "Ping" and isinstance(ping["timestamp"], int)
    await session.close()


async def test_unsubscribe_closes_the_stream(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "TrackedBooks", 1))
    await hub.receive_type("QueryResult")
    await hub.send_json({"type": "Unsubscribe", "queryId": "q1", "revision": 1})
    await _until(lambda: State.closed == ["tracked"])


async def test_disconnect_closes_every_stream(hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "TrackedBooks", 1))
    await hub.receive_type("QueryResult")
    await hub.close()
    assert State.closed == ["tracked"]


async def test_shutdown_closes_connections(host: ArcHost, hub: WebSocketSession) -> None:
    await hub.send_json(subscribe("q1", "TrackedBooks", 1))
    await hub.receive_type("QueryResult")
    await host.observables.close()
    assert await hub.receive() is None and hub.close_code == 1001
    assert State.closed == ["tracked"]


async def test_oversized_messages_close_the_socket(hub: WebSocketSession) -> None:
    await hub.send_text("x" * (64 * 1024 + 1))
    assert await hub.receive() is None and hub.close_code == 1009


async def _until(condition: Any, timeout: float = 2.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)
