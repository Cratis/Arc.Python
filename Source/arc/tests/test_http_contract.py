# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import base64
import json
import uuid

import pytest
from cratis_arc import Arc, ArcOptions, TenancyOptions
from cratis_arc.hosting import ArcHost
from starlette.testclient import TestClient

from .fixtures.library.authors import listing, registration


@pytest.fixture
def client() -> TestClient:
    registration.REGISTERED.clear()
    arc = Arc(
        "Library",
        packages=["tests.fixtures.library"],
        options=ArcOptions(environment="Development", segments_to_skip=3),
    )
    return TestClient(arc.asgi())


def principal(roles: list[str]) -> dict[str, str]:
    payload = {"identityProvider": "aad", "userId": "u1", "userDetails": "Ada", "userRoles": roles, "claims": []}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


def test_command_succeeds_with_response(client: TestClient) -> None:
    correlation = str(uuid.uuid4())
    response = client.post(
        "/api/authors/registration/register-author", json={"name": "Ada"}, headers={"X-Correlation-ID": correlation}
    )
    body = response.json()
    assert response.status_code == 200, body
    assert body["isSuccess"] and body["correlationId"] == correlation
    assert response.headers["x-correlation-id"] == correlation
    uuid.UUID(body["response"])


def test_command_rule_fails_with_400(client: TestClient) -> None:
    body = client.post("/api/authors/registration/register-author", json={"name": "A"}).json()
    assert body["validationResults"][0]["members"] == ["name"]
    assert body["validationResults"][0]["reason"] == "rule"
    assert client.post("/api/authors/registration/register-author", json={"name": "Taken"}).status_code == 400


def test_validate_route_does_not_handle(client: TestClient) -> None:
    assert client.post("/api/authors/registration/register-author/validate", json={"name": "Ada"}).status_code == 200
    assert registration.REGISTERED == []


def test_malformed_body_is_400(client: TestClient) -> None:
    response = client.post(
        "/api/authors/registration/register-author", content=b"{nope", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json()["validationResults"][0]["reason"] == "malformedRequest"


def test_roles(client: TestClient) -> None:
    route = "/api/authors/registration/remove-author"
    payload = {"id": str(uuid.uuid4())}
    assert client.post(route, json=payload).status_code == 403
    assert client.post(route, json=payload, headers=principal(["Reader"])).status_code == 403
    assert client.post(route, json=payload, headers=principal(["Admin"])).status_code == 200


def test_query_paging_and_sorting(client: TestClient) -> None:
    for name in ["Bo", "Ada", "Cy"]:
        client.post("/api/authors/registration/register-author", json={"name": name})
    body = client.get("/api/authors/listing/all-authors?sortBy=name&SORTDIRECTION=desc&page=0&pageSize=2").json()
    assert [a["name"] for a in body["data"]] == ["Cy", "Bo"]
    assert body["paging"] == {"page": 0, "size": 2, "totalItems": 3, "totalPages": 2}
    query = client.request("QUERY", "/api/authors/listing/by-name", json={"arguments": {"NAME": "Ada"}})
    assert {value.strip() for value in query.headers["cache-control"].split(",")} == {"private", "no-store"}
    assert [a["name"] for a in query.json()["data"]] == ["Ada"]
    assert client.get("/api/authors/listing/by-name").status_code == 400
    assert client.get("/api/authors/listing/all-authors?sortDirection=up").status_code == 400


def test_observable_snapshot(client: TestClient) -> None:
    listing.SUBJECT._value = listing.NOT_READY if hasattr(listing, "NOT_READY") else listing.SUBJECT._value
    from cratis_arc import NOT_READY

    listing.SUBJECT._value = NOT_READY
    assert client.get("/api/authors/listing/observe-all").status_code == 202
    listing.SUBJECT.next([listing.Author(name="Ada")])
    assert client.get("/api/authors/listing/observe-all").json()["data"] == [{"name": "Ada"}]


def test_public_query_has_private_cache_headers(client: TestClient) -> None:
    response = client.get("/api/authors/listing/all-authors")
    assert response.status_code == 200
    assert {value.strip() for value in response.headers.get("cache-control", "").split(",")} == {"private", "no-store"}
    assert "cookie" in {value.strip().lower() for value in response.headers.get("vary", "").split(",")}


@pytest.mark.parametrize("existing_vary", ["Origin", "Origin, cookie"])
def test_query_preserves_existing_vary_values(monkeypatch: pytest.MonkeyPatch, existing_vary: str) -> None:
    host = ArcHost(
        Arc(packages=["tests.fixtures.library"], options=ArcOptions(environment="Development", segments_to_skip=3))
    )
    correlation_headers = host.correlation_headers
    monkeypatch.setattr(
        host,
        "correlation_headers",
        lambda context, connection: {**correlation_headers(context, connection), "Vary": existing_vary},
    )

    response = TestClient(host).get("/api/authors/listing/all-authors")

    assert response.status_code == 200
    assert sorted(value.strip().lower() for value in response.headers["vary"].split(",")) == ["cookie", "origin"]


def test_introspection(client: TestClient) -> None:
    commands = client.get("/.cratis/commands").json()
    register = next(c for c in commands if c["name"] == "RegisterAuthor")
    assert register["route"] == "/api/authors/registration/register-author"
    assert register["documentationSummary"] == "Registers a new author."
    assert register["payloadSchema"]["required"] == ["name"]
    queries = client.get("/.cratis/queries").json()
    by_name = next(q for q in queries if q["name"] == "ByName")
    assert by_name["argumentsSchema"]["required"] == ["name"]
    assert by_name["fullyQualifiedName"].endswith("Listing.Author.ByName")


def test_authorization_written_above_the_command_decorator_still_applies() -> None:
    from cratis_arc import command, roles
    from pydantic import BaseModel

    @roles("Admin")
    @command
    class CloseLibrary(BaseModel):
        def handle(self) -> None:
            return None

    assert CloseLibrary.__arc_command__.authorization.roles == ("Admin",)  # type: ignore[attr-defined]


def test_context_names_the_tenant_header_and_lists_the_headers() -> None:
    arc = Arc(
        "Library",
        packages=["tests.fixtures.library"],
        options=ArcOptions(environment="Development", segments_to_skip=3, tenancy=TenancyOptions(header="X-Tenant")),
    )
    arc.development_header("x-client-id", "{user.id}", "The subject").development_header(" ", "ignored")
    arc.development_header("x-org-id", "{user.claims.org_id}").development_identity_headers()

    response = TestClient(arc.asgi()).get("/.cratis/context")

    assert response.status_code == 200
    assert response.json() == {
        "tenantHeader": "X-Tenant",
        "replaceIdentityHeaders": True,
        "headers": [
            {"name": "x-client-id", "value": "{user.id}", "description": "The subject"},
            {"name": "x-org-id", "value": "{user.claims.org_id}", "description": ""},
        ],
    }
    assert response.headers["cache-control"] == "no-store, private"


def test_context_defaults_to_the_tenant_header_and_no_headers(client: TestClient) -> None:
    assert client.get("/.cratis/context").json() == {
        "tenantHeader": "x-cratis-tenant-id",
        "replaceIdentityHeaders": False,
        "headers": [],
    }


def test_context_has_no_tenant_header_when_something_else_selects_the_tenant() -> None:
    arc = Arc(
        "Library",
        packages=["tests.fixtures.library"],
        options=ArcOptions(environment="Development", segments_to_skip=3, tenancy=TenancyOptions(resolver="query")),
    )

    assert TestClient(arc.asgi()).get("/.cratis/context").json()["tenantHeader"] is None
