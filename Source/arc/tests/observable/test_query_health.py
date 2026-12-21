# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

from typing import Any

import httpx
import pytest
from cratis_arc.query_health import QUERY_HEALTH_NAME, QueryHealthOptions

from .conftest import PREFIX, HostFactory, principal
from .driver import SseStream, WebSocketSession

HEALTH = "/.cratis/queries/health"


def client_for(host: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver")


async def test_health_reports_hub_subscriptions(make_host: HostFactory) -> None:
    host = make_host()
    async with client_for(host) as client:
        empty = await client.get(HEALTH)
        assert empty.status_code == 200
        assert empty.json()["data"] == {
            "connections": [],
            "totalConnections": 0,
            "totalSubscriptions": 0,
            "querySubscriptions": [],
        }

        hub = await WebSocketSession(host, "/.cratis/queries/ws", headers={"user-agent": "tests"}).open()
        connection_id = (await hub.receive())["payload"]  # type: ignore[index]
        await hub.send_json({"type": "Subscribe", "queryId": "q1", "payload": {"queryName": PREFIX + "AllBooks"}})
        await hub.receive_type("QueryResult")

        health = (await client.request("QUERY", HEALTH, json={})).json()["data"]
        assert health["totalConnections"] == 1 and health["totalSubscriptions"] == 1
        connection = health["connections"][0]
        assert connection["connectionId"] == connection_id and connection["protocol"] == "WebSocket"
        subscription = connection["subscriptions"][0]
        assert subscription["subscriptionId"] == "q1"
        assert subscription["queryIdentifier"] == PREFIX + "AllBooks"
        assert subscription["readModelType"] == PREFIX.rstrip(".")
        assert subscription["clientInfo"] == {
            "protocol": "WebSocket",
            "remoteIpAddress": "unknown",
            "userAgent": "tests",
            "userId": None,
        }
        assert subscription["lastDataServedAt"] is not None
        assert health["querySubscriptions"][0]["queryName"] == PREFIX + "AllBooks"
        assert health["querySubscriptions"][0]["subscribers"][0]["connectionId"] == connection_id

        await hub.close()
        assert (await client.get(HEALTH)).json()["data"]["totalConnections"] == 0
    await host.observables.close()


async def test_health_is_observable_over_the_hub(make_host: HostFactory) -> None:
    host = make_host()
    hub = await WebSocketSession(host, "/.cratis/queries/ws").open()
    await hub.receive()
    await hub.send_json(
        {"type": "Subscribe", "queryId": "h", "revision": 1, "payload": {"queryName": QUERY_HEALTH_NAME}}
    )
    first = await hub.receive_type("QueryResult")
    assert first["payload"]["data"]["totalSubscriptions"] == 1
    await hub.send_json(
        {"type": "Subscribe", "queryId": "q", "revision": 1, "payload": {"queryName": PREFIX + "AllBooks"}}
    )
    updates = [await hub.receive_type("QueryResult") for _ in range(2)]
    health = next(u for u in updates if u["queryId"] == "h")
    assert health["payload"]["data"]["totalSubscriptions"] == 2
    await hub.close()
    await host.observables.close()


@pytest.mark.parametrize("method", ["GET", "QUERY"])
async def test_health_query_has_private_cache_headers(client: httpx.AsyncClient, method: str) -> None:
    response = await client.request(method, HEALTH, json={} if method == "QUERY" else None)
    assert response.status_code == 200
    assert {value.strip() for value in response.headers.get("cache-control", "").split(",")} == {"private", "no-store"}
    assert "cookie" in {value.strip().lower() for value in response.headers.get("vary", "").split(",")}


async def test_health_streams_over_direct_sse(make_host: HostFactory) -> None:
    host = make_host()
    stream = await SseStream(host, HEALTH).open()
    assert (await stream.next())["data"]["totalConnections"] == 0
    await stream.close()
    await host.observables.close()
    assert stream.response_headers.get("cache-control") == "no-cache, no-store, private"
    assert "cookie" in {value.strip().lower() for value in stream.response_headers.get("vary", "").split(",")}


async def test_health_requires_an_authenticated_caller_outside_development(make_host: HostFactory) -> None:
    host = make_host(environment="Production", trust_forwarded_identity_headers=True)
    async with client_for(host) as client:
        denied = await client.get(HEALTH)
        assert denied.status_code == 403 and denied.json()["isAuthorized"] is False
        assert (await client.get(HEALTH, headers=principal())).status_code == 200
    hub = await WebSocketSession(host, "/.cratis/queries/ws").open()
    await hub.receive()
    await hub.send_json(
        {"type": "Subscribe", "queryId": "h", "revision": 1, "payload": {"queryName": QUERY_HEALTH_NAME}}
    )
    assert await hub.receive_type("Unauthorized") == {"type": "Unauthorized", "queryId": "h", "revision": 1}
    await hub.close()
    await host.observables.close()


async def test_health_roles_apply_in_every_environment(make_host: HostFactory) -> None:
    host = make_host(query_health=QueryHealthOptions(roles=("Operator",)))
    async with client_for(host) as client:
        assert (await client.get(HEALTH)).status_code == 403
        assert (await client.get(HEALTH, headers=principal(roles=("Reader",)))).status_code == 403
        assert (await client.get(HEALTH, headers=principal(roles=("Operator",)))).status_code == 200
    await host.observables.close()
