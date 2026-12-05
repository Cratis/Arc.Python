# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import asyncio
import base64
import json
from collections.abc import Callable

import pytest
from cratis_arc import Arc, ArcOptions
from cratis_arc.availability import (
    Availability,
    AvailabilityExtension,
    InMemoryAvailability,
    build_manifest,
    decode,
)
from cratis_arc.availability.manifest import decide
from starlette.testclient import TestClient

from .fleet.vessels import listing

PACKAGE = "tests.availability.fleet"
DOCK = "/api/fleet/vessels/dock/dock-vessel"
PAY = "/api/fleet/billing/pay/pay-invoice"
DOCK_NAME = "Tests.Availability.Fleet.Vessels.Dock.DockVessel"


def definition() -> Availability:
    return (
        Availability()
        .audience("Plus", "Customers on Plus")
        .audience("Admin")
        .audience("Preview")
        .block("Paid", "Sold with Plus", for_=["Plus", "Admin"])
        .scope("Tests.Availability.Fleet.Billing", with_="Paid")
    )


class FailingSource:
    def grants(self, subject: object) -> list[str]:
        raise ConnectionError("the audience store is down")


def make(
    memory: InMemoryAvailability | None = None, *, environment: str = "Development", **extension: object
) -> tuple[Arc, AvailabilityExtension]:
    memory = memory or InMemoryAvailability()
    options = ArcOptions(environment=environment, segments_to_skip=2)
    availability = AvailabilityExtension(
        definition=definition(),
        audience_source=extension.pop("audience_source", memory),  # type: ignore[arg-type]
        suspension_source=memory,
        **extension,  # type: ignore[arg-type]
    )
    arc = Arc("Fleet", packages=[PACKAGE], options=options).use(availability)
    return arc, availability


@pytest.fixture
def memory() -> InMemoryAvailability:
    return InMemoryAvailability()


@pytest.fixture
def client(memory: InMemoryAvailability) -> TestClient:
    return TestClient(make(memory)[0].asgi())


def principal(user: str) -> dict[str, str]:
    payload = {"identityProvider": "aad", "userId": user, "userDetails": user, "userRoles": [], "claims": []}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


def test_not_available_is_403(client: TestClient) -> None:
    response = client.post(DOCK, json={"vesselId": "v1"})
    body = response.json()
    assert response.status_code == 403
    assert body["isAuthorized"] is False and body["authorizationFailureReason"] == "NotAvailable"


def test_available_with_grant_and_unknown_argument_denies(client: TestClient, memory: InMemoryAvailability) -> None:
    memory.grant("Plus", tenant="Default")
    assert client.post(DOCK, json={"vesselId": "v1"}).status_code == 200
    assert client.post(DOCK, json={"vesselId": "blocked"}).status_code == 403
    # The argument is absent: unknown, and unknown denies even for notEqual.
    assert client.post(DOCK, json={}).json()["authorizationFailureReason"] == "NotAvailable"


def test_user_level_grant(client: TestClient, memory: InMemoryAvailability) -> None:
    memory.grant("Plus", user="alice")
    assert client.post(DOCK, json={"vesselId": "v1"}, headers=principal("alice")).status_code == 200
    assert client.post(DOCK, json={"vesselId": "v1"}, headers=principal("bob")).status_code == 403


def test_undeclared_audience_never_matches(client: TestClient, memory: InMemoryAvailability) -> None:
    memory.grant("Plus2")
    memory.grant("Paid")
    assert client.post(PAY, json={"amount": 1}).status_code == 403


def test_scope_gates_everything_below_the_namespace(client: TestClient, memory: InMemoryAvailability) -> None:
    assert client.post(PAY, json={"amount": 1}).status_code == 403
    memory.grant("Admin")
    assert client.post(PAY, json={"amount": 1}).status_code == 200


def test_suspended_is_403_suspended_whatever_the_gates(client: TestClient, memory: InMemoryAvailability) -> None:
    memory.grant("Plus")
    memory.suspend("Fleet/Vessels")
    body = client.post(DOCK, json={"vesselId": "v1"}).json()
    assert body["authorizationFailureReason"] == "Suspended"
    assert client.get("/api/fleet/vessels/listing/all-vessels").json()["authorizationFailureReason"] == "Suspended"
    memory.resume("Fleet/Vessels")
    memory.suspend("Fleet/Vessel")
    assert client.post(DOCK, json={"vesselId": "v1"}).status_code == 200


def test_suspending_a_read_model_suspends_its_queries(client: TestClient, memory: InMemoryAvailability) -> None:
    memory.suspend("Tests.Availability.Fleet.Vessels.Listing.Vessel")
    assert client.get("/api/fleet/vessels/listing/all-vessels").status_code == 403


def test_a_decision_that_cannot_be_made_is_retryable() -> None:
    arc, _ = make(audience_source=FailingSource())
    client = TestClient(arc.asgi())
    response = client.post(DOCK, json={"vesselId": "v1"})
    body = response.json()
    assert response.status_code == 503
    assert body["isRetryable"] is True and body["isAuthorized"] is True
    query = client.get("/api/fleet/vessels/listing/admin-vessels")
    assert query.status_code == 503 and query.json()["isRetryable"] is True
    snapshot = client.get("/.cratis/availability")
    assert snapshot.status_code == 503 and snapshot.json()["isRetryable"] is True


def test_query_gates_in_both_decorator_orders(client: TestClient, memory: InMemoryAvailability) -> None:
    assert listing.Vessel.__dict__["admin_vessels"].__arc_availability__ == {"kind": "for", "audience": "Admin"}
    assert listing.Vessel.__dict__["without_preview"].__arc_availability__ == {"kind": "not", "audience": "Preview"}
    assert client.get("/api/fleet/vessels/listing/all-vessels").status_code == 200
    assert client.get("/api/fleet/vessels/listing/admin-vessels").status_code == 403
    assert client.get("/api/fleet/vessels/listing/without-preview").status_code == 200
    memory.grant("Preview")
    memory.grant("Admin")
    assert client.get("/api/fleet/vessels/listing/admin-vessels").status_code == 200
    assert client.get("/api/fleet/vessels/listing/without-preview").status_code == 403


def test_availability_snapshot_lists_what_is_not_available(client: TestClient, memory: InMemoryAvailability) -> None:
    body = client.get("/.cratis/availability").json()
    names = {p["name"]: p for p in body["data"]["unavailable"]}
    assert names[DOCK_NAME] == {
        "name": DOCK_NAME,
        "module": "Fleet",
        "feature": "Vessels",
        "slice": "Dock",
        "reason": "NotAvailable",
    }
    assert "Tests.Availability.Fleet.Vessels.Listing.Vessel.AllVessels" not in names

    memory.grant("Plus")
    one = client.get("/.cratis/availability", params={"part": DOCK_NAME, "arguments": '{"vesselId": "blocked"}'})
    assert [p["name"] for p in one.json()["data"]["unavailable"]] == [DOCK_NAME]
    fine = client.get("/.cratis/availability", params={"part": DOCK_NAME, "arguments": '{"vesselId": "v1"}'})
    assert fine.json()["data"]["unavailable"] == []
    malformed = client.get("/.cratis/availability", params={"arguments": "[1]"})
    assert malformed.status_code == 400


async def test_availability_emits_again_when_sources_change(memory: InMemoryAvailability) -> None:
    arc, _ = make(memory)
    descriptor = arc.query("Cratis.Arc.Availability.AvailableParts.ObserveUnavailable")
    execution = await arc.query_pipeline.perform(descriptor, {"part": DOCK_NAME}, arc.context())
    assert execution.observable is not None
    iterator = execution.observable.subscribe()
    first = await asyncio.wait_for(iterator.__anext__(), 1)
    assert [p.name for p in first.unavailable] == [DOCK_NAME]
    memory.grant("Plus")
    memory.suspend("Fleet/Vessels/Dock")
    second = await asyncio.wait_for(iterator.__anext__(), 1)
    assert [(p.name, p.reason) for p in second.unavailable] == [(DOCK_NAME, "Suspended")]
    await iterator.aclose()  # type: ignore[attr-defined]


def overrides(client: TestClient, **body: list[str]) -> dict:
    response = client.post("/.cratis/availability/overrides", json=body)
    assert response.status_code == 200
    return response.json()


def test_overrides_switch_paths_and_audiences(client: TestClient, memory: InMemoryAvailability) -> None:
    applied = overrides(client, enabledAudiences=["Plus", " Plus ", ""], disabledPaths=["Fleet/Billing"])
    assert applied == {
        "enabledAudiences": ["Plus"],
        "disabledAudiences": [],
        "enabledPaths": [],
        "disabledPaths": ["Fleet/Billing"],
    }
    assert client.post(DOCK, json={"vesselId": "v1"}).status_code == 200
    memory.grant("Admin")
    assert client.post(PAY, json={"amount": 1}).status_code == 403

    overrides(client, enabledPaths=["Fleet/Vessels/Dock", "Fleet"], disabledPaths=["Fleet/Vessels/Dock"])
    assert client.post(DOCK, json={"vesselId": "v1"}).status_code == 403
    assert client.post(PAY, json={"amount": 1}).status_code == 200

    overrides(client, enabledAudiences=["Plus"], disabledAudiences=["Plus"])
    assert client.post(DOCK, json={"vesselId": "v1"}).status_code == 403
    assert client.post("/.cratis/availability/overrides", content=b"[1]").status_code == 400


def test_model(client: TestClient) -> None:
    model = client.get("/.cratis/availability/model").json()
    assert model["overrides"]["enabledPaths"] == []
    assert [a["name"] for a in model["audiences"]] == ["Admin", "Plus", "Preview"]
    assert model["blocks"] == [{"name": "Paid", "description": "Sold with Plus", "source": "", "alternatives": []}]
    assert model["gates"] == [] and model["personas"] == []


@pytest.mark.parametrize(
    "call",
    [lambda c: c.get("/.cratis/availability/model"), lambda c: c.post("/.cratis/availability/overrides", json={})],
)
def test_development_tools_are_not_served_in_production(call: Callable[[TestClient], object]) -> None:
    arc, extension = make(environment="Production")
    response = call(TestClient(arc.asgi()))
    assert response.status_code == 404  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError):
        extension.apply_overrides({"disabledPaths": ["Fleet"]})


async def test_manifest_of_the_application_decides_like_the_application() -> None:
    arc, _ = make()
    manifest = decode(json.dumps(build_manifest(arc)))
    dock = next(p for p in manifest["parts"] if p["name"] == DOCK_NAME)
    assert (dock["module"], dock["feature"], dock["slice"], dock["kind"]) == ("Fleet", "Vessels", "Dock", "command")
    pay = next(p for p in manifest["parts"] if p["name"].endswith("PayInvoice"))
    assert pay["gates"][0] == {"kind": "with", "block": "Paid"}
    assert {"kind": "slice", "path": "Fleet/Vessels/Dock", "name": "Dock"} in manifest["suspendable"]
    assert not any("AvailableParts" in p["name"] for p in manifest["parts"])
    assert (await decide(manifest, DOCK_NAME, {"audiences": ["Plus"], "arguments": {"vesselId": "v1"}}))["available"]
    assert not (await decide(manifest, pay["name"], {"audiences": ["Preview"]}))["available"]
