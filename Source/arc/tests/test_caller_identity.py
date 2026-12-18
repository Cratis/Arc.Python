# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from typing import Annotated

import httpx
import pytest
from cratis_arc import Arc, ArcOptions, CallerIdentity
from cratis_arc.artifacts import QueryFunction, QueryOptions
from cratis_arc.descriptors import describe_query
from cratis_arc.hosting import ArcHost
from cratis_arc.proxies import render_proxies

from .fixtures.owned import notes
from .fixtures.owned.notes import Note, State
from .observable.driver import SseStream, WebSocketSession

ROUTE = "/api/notes/"
PREFIX = "Tests.Fixtures.Owned.Notes.Note."


def caller(
    sub: str | None = "authenticated-id", *, preferred_username: str | None = None, name: str = "Ada"
) -> dict[str, str]:
    claims = [{"typ": t, "val": v} for t, v in (("sub", sub), ("preferred_username", preferred_username)) if v]
    payload = {"identityProvider": "aad", "userId": "other-id", "userDetails": name, "userRoles": [], "claims": claims}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


@pytest.fixture
async def host() -> AsyncIterator[ArcHost]:
    notes.reset()
    arc = Arc(
        "Owned",
        packages=["tests.fixtures.owned"],
        options=ArcOptions(environment="Development", segments_to_skip=3, observable_keep_alive_ms=0),
    )
    created = ArcHost(arc)
    yield created
    await created.observables.close()


@pytest.fixture
async def client(host: ArcHost) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as created:
        yield created


# -- S1: no identity ---------------------------------------------------------------------------------------------


async def test_anonymous_caller_is_refused_and_the_query_does_not_run(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "open-mine")
    assert response.status_code == 403 and response.json()["isAuthorized"] is False
    assert State.runs == []


async def test_anonymous_caller_is_refused_before_a_missing_argument_is_reported(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "mine")
    assert response.status_code == 403
    assert State.runs == []


# -- S2: authenticated without the claim -------------------------------------------------------------------------


@pytest.mark.parametrize("route", ["mine?category=a", "open-mine"])
async def test_authenticated_caller_without_sub_is_refused(client: httpx.AsyncClient, route: str) -> None:
    response = await client.get(ROUTE + route, headers=caller(None))
    assert response.status_code == 403 and response.json()["isAuthorized"] is False
    assert State.runs == []


async def test_the_identifier_of_the_principal_is_not_a_substitute_for_sub(client: httpx.AsyncClient) -> None:
    assert (await client.get(ROUTE + "open-mine", headers=caller(sub=""))).status_code == 403
    assert State.runs == []


# -- S3: spoofing ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["owner", "OWNER", "Owner"])
async def test_a_spoofed_value_in_the_query_string_is_ignored(client: httpx.AsyncClient, name: str) -> None:
    response = await client.get(ROUTE + f"mine?{name}=spoofed-id&category=allowed", headers=caller())
    assert response.status_code == 200
    assert response.json()["data"] == [{"holder": "authenticated-id", "category": "allowed"}]
    assert State.runs == [("authenticated-id", "allowed")]
    assert all("owner" not in {k.lower() for k in seen} for seen in State.policy_arguments)
    assert State.policy_arguments


async def test_a_spoofed_value_in_a_body_is_ignored(client: httpx.AsyncClient) -> None:
    response = await client.request(
        "QUERY",
        ROUTE + "mine",
        json={"arguments": {"OWNER": "spoofed-id", "category": "allowed"}},
        headers=caller(),
    )
    assert response.status_code == 200
    assert State.runs == [("authenticated-id", "allowed")]
    assert all("owner" not in {k.lower() for k in seen} for seen in State.policy_arguments)


async def test_a_spoofed_value_is_not_a_validation_error_when_the_caller_has_no_identity(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get(ROUTE + "open-mine?owner=spoofed-id")
    assert response.status_code == 403
    assert State.runs == []


# -- S4: user name -----------------------------------------------------------------------------------------------


async def test_user_name_is_the_preferred_username_claim(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "named?userName=spoofed", headers=caller(preferred_username="ada@example.com"))
    assert response.json()["data"] == [{"holder": "ada@example.com", "category": ""}]


async def test_user_name_falls_back_to_the_name_of_the_principal(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "named", headers=caller(name="Ada"))
    assert response.json()["data"] == [{"holder": "Ada", "category": ""}]


async def test_user_name_does_not_need_the_sub_claim(client: httpx.AsyncClient) -> None:
    assert (await client.get(ROUTE + "named", headers=caller(None))).status_code == 200


# -- S5: observable transports -----------------------------------------------------------------------------------


async def test_waiting_for_the_first_result_refuses_an_anonymous_caller(client: httpx.AsyncClient) -> None:
    response = await client.get(ROUTE + "observe-mine?waitForFirstResult=true")
    assert response.status_code == 403 and State.runs == []


async def test_waiting_for_the_first_result_ignores_a_spoofed_value(client: httpx.AsyncClient) -> None:
    State.stream.next([Note(holder="x", category="y")])
    response = await client.get(ROUTE + "observe-mine?OWNER=spoofed-id&waitForFirstResult=true", headers=caller())
    assert response.status_code == 200
    assert State.runs == [("authenticated-id", "none")]


async def test_direct_sse_refuses_anonymous_and_ignores_a_spoofed_value(host: ArcHost) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://testserver") as client:
        denied = await client.get(ROUTE + "observe-mine", headers={"accept": "text/event-stream"})
        assert denied.status_code == 403 and State.runs == []
    stream = await SseStream(host, ROUTE + "observe-mine", caller(), {"OWNER": "spoofed-id"}).open()
    try:
        await stream.next()
    finally:
        await stream.close()
    assert State.runs == [("authenticated-id", "none")]


def subscribe(name: str, **arguments: str) -> dict[str, object]:
    return {
        "type": "Subscribe",
        "queryId": "q1",
        "revision": 1,
        "payload": {"queryName": PREFIX + name, "arguments": arguments},
    }


async def test_websocket_hub_refuses_anonymous(host: ArcHost) -> None:
    session = await WebSocketSession(host, "/.cratis/queries/ws").open()
    await session.receive_type("Connected")
    await session.send_json(subscribe("ObserveMine", owner="spoofed-id"))
    assert (await session.receive_type("Unauthorized"))["queryId"] == "q1"
    assert State.runs == []
    await session.close()


async def test_websocket_hub_ignores_a_spoofed_value(host: ArcHost) -> None:
    State.stream.next([Note(holder="x", category="y")])
    session = await WebSocketSession(host, "/.cratis/queries/ws", caller()).open()
    await session.receive_type("Connected")
    await session.send_json(subscribe("ObserveMine", OWNER="spoofed-id", category="allowed"))
    assert (await session.receive_type("QueryResult"))["payload"]["isSuccess"] is True
    assert State.runs == [("authenticated-id", "allowed")]
    await session.close()


# -- S6: not part of the contract --------------------------------------------------------------------------------


def test_the_parameter_is_not_a_query_argument() -> None:
    arc = Arc("Owned", packages=["tests.fixtures.owned"], options=ArcOptions(segments_to_skip=3)).build()
    mine = arc.query(PREFIX + "Mine")
    assert [p.name for p in mine.parameters] == ["category"]
    assert [(p.name, p.part) for p in mine.caller_identity] == [("owner", CallerIdentity.ID)]


async def test_the_parameter_is_not_in_the_api_description(client: httpx.AsyncClient) -> None:
    description = (await client.get("/.cratis/queries")).text
    assert "mine" in description.lower()
    assert '"owner"' not in description and "userName" not in description


def test_the_parameter_is_not_in_the_generated_proxy() -> None:
    arc = Arc("Owned", packages=["tests.fixtures.owned"], options=ArcOptions(segments_to_skip=3))
    rendered = {f.path: f.content for f in render_proxies(arc)}
    proxy = next(content for path, content in rendered.items() if path.endswith("Mine.ts"))
    assert "category" in proxy and "owner" not in proxy.lower()


# -- S7: registration --------------------------------------------------------------------------------------------


def _describe(function: QueryFunction) -> None:
    describe_query(function, {}, ArcOptions().routes)


def as_int(owner: Annotated[int, CallerIdentity.ID]) -> list[Note]:
    return []


def as_optional(owner: Annotated[str | None, CallerIdentity.ID]) -> list[Note]:
    return []


def as_list(owner: Annotated[list[str], CallerIdentity.ID]) -> list[Note]:
    return []


@pytest.mark.parametrize("declared", [as_int, as_optional, as_list])
def test_an_unsupported_parameter_type_fails_at_registration(declared: object) -> None:
    with pytest.raises(TypeError, match="owner"):
        _describe(QueryFunction(declared, QueryOptions()))
