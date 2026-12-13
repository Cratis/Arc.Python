# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import asyncio
import base64
import json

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
from cratis_arc.availability.overrides import OverrideManifest, encode_overrides
from cratis_arc.rehearsals import AVAILABILITY_OVERRIDES_HEADER, REHEARSAL_HEADER, RehearsalOverrides, SwitchingOptions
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
    memory: InMemoryAvailability | None = None,
    *,
    environment: str = "Development",
    trust: bool | None = None,
    switching: SwitchingOptions | None = None,
    **extension: object,
) -> tuple[Arc, AvailabilityExtension]:
    memory = memory or InMemoryAvailability()
    options = ArcOptions(
        environment=environment,
        segments_to_skip=2,
        trust_forwarded_identity_headers=trust,
        switching=switching or SwitchingOptions(),
    )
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


def overrides_for(arc: Arc, **switches: str) -> dict[str, str]:
    """The overrides header against the application's own manifest, read without a request."""
    manifest = arc.features["availability"].override_manifest
    entries = {key.replace("__", "/").replace("_", ":", 1): value for key, value in switches.items()}
    assert set(entries) <= set(manifest.entries)
    return {AVAILABILITY_OVERRIDES_HEADER: encode_overrides(manifest, entries)}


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


def overrides(client: TestClient, **switches: str) -> dict[str, str]:
    """The header that switches entries (``audience_Plus="on"``, ``part_Fleet__Billing="off"``) for one request."""
    model = client.get("/.cratis/availability/model").json()
    manifest = OverrideManifest(tuple(model["entries"]), model["manifestVersion"])
    entries = {key.replace("__", "/").replace("_", ":", 1): value for key, value in switches.items()}
    assert set(entries) <= set(manifest.entries)
    return {AVAILABILITY_OVERRIDES_HEADER: encode_overrides(manifest, entries)}  # type: ignore[arg-type]


def test_overrides_switch_paths_and_audiences_for_one_request(client: TestClient, memory: InMemoryAvailability) -> None:
    switched = overrides(client, audience_Plus="on", part_Fleet__Billing="off")
    assert client.post(DOCK, json={"vesselId": "v1"}, headers=switched).status_code == 200
    assert client.post(DOCK, json={"vesselId": "v1"}).status_code == 403
    memory.grant("Admin")
    assert client.post(PAY, json={"amount": 1}, headers=switched).status_code == 403
    assert client.post(PAY, json={"amount": 1}).status_code == 200

    memory.withdraw("Admin")
    switched = overrides(client, part_Fleet="on", part_Fleet__Vessels__Dock="off")
    assert client.post(DOCK, json={"vesselId": "v1"}, headers=switched).status_code == 403
    assert client.post(PAY, json={"amount": 1}, headers=switched).status_code == 200

    switched = overrides(client, audience_Plus="off")
    memory.grant("Plus")
    assert client.post(DOCK, json={"vesselId": "v1"}, headers=switched).status_code == 403


def test_suspensions_are_never_overridden(client: TestClient, memory: InMemoryAvailability) -> None:
    memory.suspend("Fleet/Vessels")
    switched = overrides(client, audience_Plus="on", part_Fleet__Vessels="on")
    body = client.post(DOCK, json={"vesselId": "v1"}, headers=switched).json()
    assert body["authorizationFailureReason"] == "Suspended"


def test_overrides_that_cannot_be_decoded_are_dropped(client: TestClient, memory: InMemoryAvailability) -> None:
    memory.grant("Plus")
    for value in ("v1.0123456789abcdef.AQ", "v2.x.y", "nonsense", "v1.69cd5d8b63aa83f5.!!"):
        response = client.post(DOCK, json={"vesselId": "v1"}, headers={AVAILABILITY_OVERRIDES_HEADER: value})
        assert response.status_code == 200
    reserved = overrides(client, audience_Admin="on")[AVAILABILITY_OVERRIDES_HEADER][:-2] + "Aw"
    assert (
        client.post(DOCK, json={"vesselId": "v1"}, headers={AVAILABILITY_OVERRIDES_HEADER: reserved}).status_code == 200
    )


def test_model(client: TestClient) -> None:
    model = client.get("/.cratis/availability/model").json()
    assert model["overrides"]["enabledPaths"] == []
    assert [a["name"] for a in model["audiences"]] == ["Admin", "Plus", "Preview"]
    assert model["blocks"] == [{"name": "Paid", "description": "Sold with Plus", "source": "", "alternatives": []}]
    assert model["gates"] == [] and model["personas"] == []
    assert model["entries"] == [
        "audience:Admin",
        "audience:Plus",
        "audience:Preview",
        "part:Fleet",
        "part:Fleet/Billing",
        "part:Fleet/Billing/Pay",
        "part:Fleet/Vessels",
        "part:Fleet/Vessels/Dock",
        "part:Fleet/Vessels/Listing",
    ]
    assert (
        model["manifestVersion"]
        == OverrideManifest.of(["Admin", "Plus", "Preview"], [e[5:] for e in model["entries"][3:]]).version
    )


def test_model_reports_the_overrides_of_the_request(client: TestClient) -> None:
    switched = overrides(client, audience_Plus="on", part_Fleet__Billing="off")
    model = client.get("/.cratis/availability/model", headers=switched).json()
    assert model["overrides"] == {
        "enabledAudiences": ["Plus"],
        "disabledAudiences": [],
        "enabledPaths": [],
        "disabledPaths": ["Fleet/Billing"],
    }


def test_model_is_a_discovery_route_outside_development() -> None:
    arc, _ = make(environment="Production", trust=True)
    client = TestClient(arc.asgi())
    assert client.get("/.cratis/availability/model").status_code == 401
    assert client.get("/.cratis/availability/model", headers=principal("alice")).status_code == 200


def test_the_host_wide_overrides_post_is_gone(client: TestClient) -> None:
    assert client.post("/.cratis/availability/overrides", json={"disabledPaths": ["Fleet"]}).status_code == 404


def test_overrides_are_dropped_outside_development_without_a_permission(memory: InMemoryAvailability) -> None:
    arc, _ = make(memory, environment="Production", trust=True)
    client = TestClient(arc.asgi())
    switched = overrides_for(arc, audience_Plus="on")
    assert client.post(DOCK, json={"vesselId": "v1"}, headers={**principal("alice"), **switched}).status_code == 403


def test_production_always_runs_as_declared(memory: InMemoryAvailability) -> None:
    arc, _ = make(memory, environment="Production", trust=True, switching=SwitchingOptions(True, True))
    arc.with_rehearsal("Staging", authorize=allow, overrides=RehearsalOverrides.allow("widen", authorize=allow))
    client = TestClient(arc.asgi())
    switched = overrides_for(arc, audience_Admin="on")
    assert client.post(PAY, json={"amount": 1}, headers={**principal("alice"), **switched}).status_code == 403


def allow() -> bool:
    return True


def in_staging(arc: Arc, permission: str) -> TestClient:
    """Production with a Staging rehearsal everyone authenticated may select and override in, as far as permission."""
    arc.options.switching = SwitchingOptions(allow_rehearsal_switching=True)
    arc.with_rehearsal("Staging", authorize=allow, overrides=RehearsalOverrides.allow(permission, authorize=allow))
    return TestClient(arc.asgi())


def test_narrow_permission_switches_off_only_inside_a_rehearsal(memory: InMemoryAvailability) -> None:
    arc, _ = make(memory, environment="Production", trust=True)
    client = in_staging(arc, "narrow")
    caller = {**principal("alice"), REHEARSAL_HEADER: "Staging"}
    widening = overrides_for(arc, audience_Admin="on")
    assert client.post(PAY, json={"amount": 1}, headers={**caller, **widening}).status_code == 403
    memory.grant("Plus")
    narrowing = overrides_for(arc, audience_Plus="off")
    assert client.post(DOCK, json={"vesselId": "v1"}, headers={**caller, **narrowing}).status_code == 403
    assert client.post(DOCK, json={"vesselId": "v1"}, headers=caller).status_code == 200
    # Anonymous callers may not select the rehearsal, and production ignores the overrides.
    assert (
        client.post(DOCK, json={"vesselId": "v1"}, headers={**narrowing, REHEARSAL_HEADER: "Staging"}).status_code
        == 403
    )
    assert client.post(DOCK, json={"vesselId": "v1"}, headers=narrowing).status_code == 200


def test_widen_permission_switches_on_and_off_inside_a_rehearsal(memory: InMemoryAvailability) -> None:
    arc, _ = make(memory, environment="Production", trust=True)
    client = in_staging(arc, "widen")
    switched = {**principal("alice"), REHEARSAL_HEADER: "Staging", **overrides_for(arc, audience_Admin="on")}
    assert client.post(PAY, json={"amount": 1}, headers=switched).status_code == 200


def test_overrides_need_the_audience_the_rehearsal_declares_for_them(memory: InMemoryAvailability) -> None:
    arc, _ = make(memory, environment="Production", trust=True, switching=SwitchingOptions(False, True))
    arc.with_rehearsal(
        "Staging", available_for="Plus", overrides=RehearsalOverrides.allow("widen", available_for="Admin")
    )
    client = TestClient(arc.asgi())
    memory.grant("Plus", user="alice")
    memory.grant("Plus", user="bob")
    memory.grant("Admin", user="bob")
    # Rehearsal-level grants never let a caller override availability, nor select the rehearsal.
    memory.grant("Admin", rehearsal="Staging")
    switched = {REHEARSAL_HEADER: "Staging", **overrides_for(arc, part_Fleet__Billing="off")}
    assert client.post(PAY, json={"amount": 1}, headers={**principal("alice"), **switched}).status_code == 200
    assert client.post(PAY, json={"amount": 1}, headers={**principal("bob"), **switched}).status_code == 403
    assert client.post(PAY, json={"amount": 1}, headers={**principal("carol"), **switched}).status_code == 403


def test_a_rehearsal_preset_grants_and_suspends(memory: InMemoryAvailability) -> None:
    arc, _ = make(memory)
    arc.with_rehearsal("Staging", grants=["Plus", "Undeclared"], suspends=["Fleet/Billing"])
    client = TestClient(arc.asgi())
    memory.grant("Admin")
    staging = {REHEARSAL_HEADER: "staging"}
    assert client.post(DOCK, json={"vesselId": "v1"}, headers=staging).status_code == 200
    assert client.post(DOCK, json={"vesselId": "v1"}).status_code == 403
    suspended = client.post(PAY, json={"amount": 1}, headers=staging).json()
    assert suspended["authorizationFailureReason"] == "Suspended"
    assert client.post(PAY, json={"amount": 1}).status_code == 200
    # The preset's suspension cannot be overridden either.
    switched = {**staging, **overrides(client, part_Fleet__Billing="on")}
    assert client.post(PAY, json={"amount": 1}, headers=switched).json()["authorizationFailureReason"] == "Suspended"


def test_sources_grant_and_suspend_at_the_rehearsal_level(memory: InMemoryAvailability) -> None:
    arc, _ = make(memory)
    arc.with_rehearsal("Staging").with_rehearsal("Demo")
    client = TestClient(arc.asgi())
    memory.grant("Plus", rehearsal="Staging")
    memory.grant("Admin")
    memory.suspend("Fleet/Billing", rehearsal="staging")
    assert client.post(DOCK, json={"vesselId": "v1"}, headers={REHEARSAL_HEADER: "Staging"}).status_code == 200
    assert client.post(DOCK, json={"vesselId": "v1"}, headers={REHEARSAL_HEADER: "Demo"}).status_code == 403
    assert client.post(PAY, json={"amount": 1}, headers={REHEARSAL_HEADER: "Staging"}).status_code == 403
    assert client.post(PAY, json={"amount": 1}, headers={REHEARSAL_HEADER: "Demo"}).status_code == 200
    memory.resume("Fleet/Billing", rehearsal="Staging")
    assert client.post(PAY, json={"amount": 1}, headers={REHEARSAL_HEADER: "Staging"}).status_code == 200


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
