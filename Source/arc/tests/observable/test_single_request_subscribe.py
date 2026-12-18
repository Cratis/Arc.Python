# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest
from cratis_arc import ArcContext
from cratis_arc.descriptors import QueryDescriptor
from cratis_arc.rehearsals import EXPECTED_REHEARSAL_HEADER, REHEARSAL_HEADER

from .conftest import PREFIX, HostFactory, book, principal
from .driver import SseStream
from .fixtures.books.catalog import Book, State

HUB = "/.cratis/queries/sse"


def encode(value: str | bytes | dict[str, Any]) -> str:
    if isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, str):
        value = value.encode("utf-8")
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def subscription(name: str = "AllBooks", **request: Any) -> dict[str, Any]:
    return {"queryId": "q1", "revision": 2, "request": {"queryName": PREFIX + name, **request}}


async def test_initial_subscribe_is_off_by_default(client: httpx.AsyncClient) -> None:
    response = await client.get(HUB, params={"subscribe": encode(subscription())})
    assert response.status_code == 400


@pytest.mark.parametrize(
    "encoded",
    [
        "",
        "!!!!",
        encode(b"\xff"),
        encode("{"),
        encode("[]"),
        encode({**subscription(), "queryId": ""}),
        encode({**subscription(), "revision": 0}),
        encode({**subscription(), "revision": True}),
        encode({**subscription(), "request": {}}),
    ],
)
async def test_malformed_initial_subscription_is_400(make_host: HostFactory, encoded: str) -> None:
    host = make_host(single_request_subscribe=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as client:
        response = await client.get(HUB, params={"subscribe": encoded})
    assert response.status_code == 400


async def test_initial_subscribe_limit_counts_the_encoded_parameter(make_host: HostFactory) -> None:
    host = make_host(single_request_subscribe=True)
    encoded = encode(json.dumps(subscription()).ljust(3072))  # 3072 UTF-8 bytes encode to exactly 4 KiB.

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as client:
        response = await client.get(HUB, params={"subscribe": encoded + "a"})
    assert response.status_code == 414

    stream = await SseStream(host, HUB, query={"subscribe": encoded}).open()
    try:
        assert stream.status == 200
        assert (await stream.next())["type"] == "Connected"
        assert (await stream.next())["type"] == "QueryResult"
    finally:
        await stream.close()


@pytest.mark.parametrize(
    ("headers", "allowed_origins"),
    [
        ([("origin", "http://other.test")], None),
        ([("origin", "http://testserver:81")], None),
        ([("origin", "https://testserver")], None),
        ([("origin", "http://testserver/path")], None),
        ([("origin", "http://testserver?")], None),
        ([("origin", "http://ada@testserver")], None),
        ([("origin", "")], None),
        ([("origin", "null")], None),
        ([("origin", "http://testserver"), ("origin", "http://testserver")], None),
        ([("sec-fetch-site", "CROSS-SITE")], ("*",)),
        (
            [
                ("origin", "https://public.test"),
                ("forwarded", "host=public.test;proto=https"),
                ("x-forwarded-host", "public.test"),
                ("x-forwarded-proto", "https"),
            ],
            None,
        ),
    ],
)
async def test_origin_gate_refuses_before_decoding_or_checking_size(
    make_host: HostFactory, headers: list[tuple[str, str]], allowed_origins: tuple[str, ...] | None
) -> None:
    host = make_host(single_request_subscribe=True, allowed_websocket_origins=allowed_origins)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as client:
        for encoded in ("!!!!", "!" * 4097):
            assert (await client.get(HUB, params={"subscribe": encoded}, headers=headers)).status_code == 403


@pytest.mark.parametrize(
    ("scheme", "headers", "allowed_origins"),
    [
        ("http", {}, None),
        ("http", {"origin": "HTTP://TestServer:80/"}, None),
        ("https", {"origin": "https://testserver", "host": "testserver:443"}, None),
        ("https", {"origin": "https://testserver:8443", "host": "testserver:8443"}, None),
        ("http", {"origin": "http://[::1]:90", "host": "[0:0:0:0:0:0:0:1]:90"}, None),
        ("http", {"origin": "https://ui.test", "sec-fetch-site": "cross-site"}, (" HTTPS://UI.TEST:443/ ",)),
        ("http", {"origin": "null"}, ("*",)),
    ],
)
async def test_a_trusted_initial_subscribe_sends_connected_then_a_result(
    make_host: HostFactory, scheme: str, headers: dict[str, str], allowed_origins: tuple[str, ...] | None
) -> None:
    host = make_host(single_request_subscribe=True, allowed_websocket_origins=allowed_origins)
    State.books.next([Book(id="1", title="Émigré")])
    payload = {
        **subscription("BooksTitled", arguments={"title": "Émigré"}, transferMode="full"),
        "connectionId": "ignored",
    }
    stream = SseStream(host, HUB, headers=headers, query={"subscribe": encode(payload)})
    stream.scope["scheme"] = scheme
    await stream.open()
    try:
        assert stream.status == 200
        connected = await stream.next()
        assert connected["type"] == "Connected"
        assert connected["supportsSingleRequestSubscribe"] is True
        assert connected["payload"] != "ignored"
        result = await stream.next()
        assert (result["type"], result["queryId"], result["revision"]) == ("QueryResult", "q1", 2)
        assert result["payload"]["data"] == [book("1", "Émigré")]
    finally:
        await stream.close()


async def test_denied_initial_query_emits_connected_then_unauthorized_without_data(make_host: HostFactory) -> None:
    host = make_host(single_request_subscribe=True)
    stream = await SseStream(
        host, HUB, headers=principal("ada"), query={"subscribe": encode(subscription("RestrictedBooks"))}
    ).open()
    try:
        assert stream.status == 200
        assert (await stream.next())["type"] == "Connected"
        assert await stream.next() == {"type": "Unauthorized", "queryId": "q1", "revision": 2}
        State.books.next([Book(id="1", title="Private")])
        assert await stream.nothing_within()
    finally:
        await stream.close()


async def test_initial_query_uses_the_get_context_and_disconnect_cancels_it(make_host: HostFactory) -> None:
    host = make_host(single_request_subscribe=True)
    host.arc.with_rehearsal("Staging")
    contexts: list[tuple[str, str, str | None]] = []

    async def capture(context: ArcContext, descriptor: QueryDescriptor) -> None:
        contexts.append((context.principal.id, context.tenant_id, context.rehearsal.name))

    host.arc.add_query_filter(capture)
    headers = {
        **principal("ada", roles=("Librarian",)),
        "x-cratis-tenant-id": "library",
        REHEARSAL_HEADER: "Staging",
        EXPECTED_REHEARSAL_HEADER: "Staging",
    }
    stream = await SseStream(
        host, HUB, headers=headers, query={"subscribe": encode(subscription("TrackedBooks"))}
    ).open()
    try:
        connected = await stream.next()
        assert (await stream.next())["payload"]["data"] == [book("1", "Tracked")]
        assert contexts == [("ada", "library", "Staging")]
    finally:
        await stream.close()

    assert State.closed == ["tracked"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as client:
        response = await client.post(
            HUB + "/subscribe", json={**subscription(), "connectionId": connected["payload"]}, headers=headers
        )
    assert response.status_code == 404


async def test_an_enabled_connection_without_an_initial_subscription_accepts_a_subscribe_post(
    make_host: HostFactory,
) -> None:
    host = make_host(single_request_subscribe=True)
    stream = await SseStream(host, HUB).open()
    try:
        connected = await stream.next()
        assert connected["type"] == "Connected" and connected["supportsSingleRequestSubscribe"] is True
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as client:
            response = await client.post(
                HUB + "/subscribe", json={**subscription(), "connectionId": connected["payload"]}
            )
        assert response.status_code == 200
        assert (await stream.next())["type"] == "QueryResult"
    finally:
        await stream.close()


async def test_post_controls_a_get_created_subscription_using_the_same_revision_order(make_host: HostFactory) -> None:
    host = make_host(single_request_subscribe=True)
    payload = subscription()
    stream = await SseStream(host, HUB, query={"subscribe": encode(payload)}).open()
    try:
        connected = await stream.next()
        assert (await stream.next())["type"] == "QueryResult"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as client:
            target = {"connectionId": connected["payload"], "queryId": "q1", "revision": 2}
            assert (await client.post(HUB + "/unsubscribe", json=target)).status_code == 200
            assert (await client.post(HUB + "/subscribe", json={**payload, **target})).status_code == 200
        State.books.next([Book(id="1", title="After unsubscribe")])
        assert await stream.nothing_within()
    finally:
        await stream.close()
