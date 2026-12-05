# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from cratis_arc import Arc, ArcOptions, Result, ValidationResult
from cratis_arc.event_model import (
    AUTOMATION,
    STATE_CHANGE,
    STATE_VIEW,
    EventModelError,
    add_contributor,
    build,
    event_model_directory,
    events_of_annotation,
    generate,
    write_event_model,
)
from cratis_arc.event_model.hosting import _asset
from starlette.testclient import TestClient

from .fixtures.shop.notifications import notifying
from .fixtures.shop.orders.cancelling import CancellationReceipt, OrderCancelled
from .fixtures.shop.orders.shipping import OrderShipped

SHOP = "tests.event_model.fixtures.shop"


def shop(**options: Any) -> Arc:
    options = {"environment": "Development", "segments_to_skip": 3, **options}
    arc = Arc("Shop", packages=[SHOP], options=ArcOptions(**options))
    add_contributor(arc, notifying.contribute)
    return arc


def by_name(arc: Arc) -> dict[str, Any]:
    return {s.name: s for s in build(arc).slices}


# -- building ---------------------------------------------------------------------------------------------------


def test_events_come_from_lists_tuples_results_and_unions() -> None:
    annotation = tuple[CancellationReceipt, list[OrderCancelled]] | Result[OrderShipped, ValidationResult]
    assert events_of_annotation(annotation) == [OrderCancelled, OrderShipped]
    assert events_of_annotation(CancellationReceipt) == []
    assert events_of_annotation(None) == []


def test_slices_are_classified_with_their_events() -> None:
    slices = by_name(shop())

    placing = slices["Placing"]
    assert placing.type == STATE_CHANGE and placing.key == ("Shop", "Orders", "Placing")
    assert [e.name for e in placing.events] == ["OrderPlaced"]
    assert placing.events[0].tags == ("orders",)
    assert [e.name for e in slices["Shipping"].events] == ["OrderShipped"]
    assert [e.name for e in slices["Cancelling"].events] == ["OrderCancelled"]

    listing = slices["Listing"]
    assert listing.type == STATE_VIEW and listing.model.__name__ == "Order"
    assert [q.name for q in listing.queries] == ["AllOrders", "ByItem"]
    assert [(e.name, e.owner) for e in listing.external] == [
        ("OrderPlaced", ("Shop", "Orders", "Placing")),
        ("OrderShipped", ("Shop", "Orders", "Shipping")),
    ]

    notifying_slice = slices["Notifying"]
    assert notifying_slice.type == AUTOMATION
    assert [e.name for e in notifying_slice.events] == ["CustomerNotified"]
    assert [e.owner for e in notifying_slice.external] == [("Shop", "Orders", "Shipping")]


def test_facts_come_before_what_uses_them() -> None:
    built = build(shop())
    assert [s.label for s in built.slices] == [
        "Shop/Orders/Cancelling",
        "Shop/Orders/Placing",
        "Shop/Orders/Shipping",
        "Shop/Orders/Listing",
        "Shop/Notifications/Notifying",
    ]
    assert built.problems == []


def test_declared_ids_are_shown_in_the_configured_style() -> None:
    assert by_name(shop())["Placing"].display_name(by_name(shop())["Placing"].commands[0]) == "PlaceOrder"
    kebab = by_name(shop(display_names="kebab_case"))["Placing"]
    assert kebab.display_name(kebab.commands[0]) == "place-order"
    assert kebab.events[0].name == "order-placed"


def test_missing_pieces_are_reported_and_strict_mode_rejects_them(tmp_path: Path) -> None:
    arc = Arc("Drafts", packages=["tests.event_model.fixtures.drafts"], options=ArcOptions(segments_to_skip=3))
    assert build(arc).problems == [
        "Drafts: its command appends no events",
        "Drafts/Dashboards: a view that consumes no events (declare `consumes=` on the read model)",
    ]
    with pytest.raises(EventModelError) as raised:
        write_event_model(arc, tmp_path, strict=True)
    assert len(raised.value.problems) == 2
    assert not any(tmp_path.iterdir())


# -- documents --------------------------------------------------------------------------------------------------


def test_documents_and_board_links() -> None:
    generated = generate(shop())
    documents = generated.catalog["documents"]
    assert [(d["id"], d["kind"], d["parentId"]) for d in documents] == [
        ("shop", "assembly", None),
        ("shop.Shop", "module", "shop"),
        ("shop.Shop.Orders", "feature", "shop.Shop"),
        ("shop.Shop.Notifications", "feature", "shop.Shop"),
    ]
    model = json.loads(generated.files["shop.model.json"])
    assert model["success"] is True
    features = model["eventModel"]["collections"][0]["modules"][0]["features"]
    assert [f["name"] for f in features] == ["Orders", "Notifications"]
    slices = {s["name"]: s for f in features for s in f["slices"]}
    placed = slices["Placing"]["events"][0]
    assert slices["Placing"]["command"]["name"] == "PlaceOrder"
    assert {"propertyName": "item", "rules": [{"ruleType": "minLength", "errorMessage": ""}]} in slices["Placing"][
        "command"
    ]["rules"]
    consumed = slices["Listing"]["events"][0]
    assert consumed["name"] == "OrderPlaced" and consumed["sourceEventId"] == placed["id"]
    assert slices["Listing"]["queries"][1]["parameters"] == [{"name": "item", "type": 0}]
    trigger = slices["Notifying"]["automationTrigger"]
    assert trigger["type"] == 1 and trigger["eventId"] == slices["Shipping"]["events"][0]["id"]


def test_a_feature_document_does_not_link_outside_itself() -> None:
    generated = generate(shop())
    model = json.loads(generated.files["shop.Shop.Notifications.model.json"])
    notifying_slice = model["eventModel"]["collections"][0]["modules"][0]["features"][0]["slices"][0]
    assert "sourceEventId" not in notifying_slice["externalEvents"][0]
    assert notifying_slice["automationTrigger"] == {"type": 3, "description": ""}


def test_screenplay_source() -> None:
    source = generate(shop()).files["shop.Shop.Orders.screenplay"]
    assert source.startswith("module Shop\n  feature Orders\n    slice StateChange Cancelling\n")
    assert (
        "      command PlaceOrder\n"
        '        description "Places an order for an item."\n'
        "        orderId Uuid identifier\n"
        "        item String\n"
        "        quantity Int\n"
        "        note String optional\n"
        "        produces OrderPlaced\n"
        "          for orderId\n"
    ) in source
    assert "      event OrderPlaced\n        item String\n        orderId Uuid\n        quantity Int\n" in source
    assert "      query ByItem => observable Order[]\n        filter item String optional\n" in source
    notifications = generate(shop()).files["shop.Shop.Notifications.screenplay"]
    assert "      reaction NotifyCustomer\n        when OrderShipped\n" in notifications


# -- the build step ---------------------------------------------------------------------------------------------


def test_build_step_writes_catalog_models_and_sources(tmp_path: Path) -> None:
    arc = shop(metadata_directory=str(tmp_path))
    assert event_model_directory(arc) == tmp_path / "event_model"
    stale = tmp_path / "event_model" / "gone.model.json"
    stale.parent.mkdir()
    stale.write_text("{}")

    result = write_event_model(arc)
    names = sorted(p.name for p in result.directory.iterdir())
    assert names == [
        "catalog.json",
        "shop.Shop.Notifications.model.json",
        "shop.Shop.Notifications.screenplay",
        "shop.Shop.Orders.model.json",
        "shop.Shop.Orders.screenplay",
        "shop.Shop.model.json",
        "shop.Shop.screenplay",
        "shop.model.json",
        "shop.screenplay",
    ]
    assert json.loads((result.directory / "catalog.json").read_text())["project"] == {"id": "shop", "name": "Shop"}
    assert write_event_model(arc).written == []


def test_default_directory_is_inside_the_application_package() -> None:
    directory = event_model_directory(shop())
    assert directory is not None
    assert directory.parts[-4:] == ("fixtures", "shop", ".cratis", "event_model")


# -- serving ----------------------------------------------------------------------------------------------------


def test_routes_compute_the_model_in_development() -> None:
    client = TestClient(shop().asgi())
    response = client.get("/.cratis/event-model", follow_redirects=False)
    assert response.status_code == 301 and response.headers["location"] == "/.cratis/event-model/"

    hierarchy = client.get("/.cratis/event-model/hierarchy")
    assert hierarchy.status_code == 200 and hierarchy.headers["cache-control"] == "no-store"
    assert hierarchy.json()[0]["id"] == "shop"

    model = client.get("/.cratis/event-model/documents/shop/shop.Shop.Orders/model")
    assert model.headers["content-type"].startswith("application/json")
    assert model.json()["eventModel"]["name"] == "Orders"
    source = client.get("/.cratis/event-model/documents/shop/shop.Shop.Orders/source")
    assert source.text.startswith("module Shop")
    assert client.get("/.cratis/event-model/documents/shop/unknown/model").status_code == 404
    assert client.get("/.cratis/event-model/documents/other/shop/model").status_code == 404

    index = client.get("/.cratis/event-model/")
    assert index.status_code == 200 and '<div id="root">' in index.text


def test_embedded_model_is_served_outside_development(tmp_path: Path) -> None:
    write_event_model(shop(metadata_directory=str(tmp_path)))
    arc = shop(environment="Production", event_model=True, introspection="anonymous", metadata_directory=str(tmp_path))
    client = TestClient(arc.asgi())
    assert [d["id"] for d in client.get("/.cratis/event-model/hierarchy").json()[0]["documents"]][0] == "shop"


def test_production_needs_opt_in_and_authentication(tmp_path: Path) -> None:
    hidden = shop(environment="Production", metadata_directory=str(tmp_path))
    assert TestClient(hidden.asgi()).get("/.cratis/event-model/hierarchy").status_code == 404

    enabled = shop(environment="Production", event_model=True, metadata_directory=str(tmp_path))
    client = TestClient(enabled.asgi())
    assert client.get("/.cratis/event-model/hierarchy").status_code == 401

    anonymous = shop(environment="Production", event_model=True, introspection="anonymous")
    anonymous.options.metadata_directory = str(tmp_path)
    assert TestClient(anonymous.asgi()).get("/.cratis/event-model/hierarchy").json() == []

    removed = shop(introspection=False)
    assert TestClient(removed.asgi()).get("/.cratis/event-model/hierarchy").status_code == 404


@pytest.mark.parametrize(
    "path",
    ["assets/../../__init__.py", "assets/%2e%2e/%2e%2e/__init__.py", "assets/..%2f..%2f__init__.py", "../store.py"],
)
def test_assets_cannot_leave_the_explorer(path: str) -> None:
    assert _asset(path).status_code == 404


def test_assets_are_served_with_their_type() -> None:
    client = TestClient(shop().asgi())
    index = client.get("/.cratis/event-model/").text
    script = index.split('src="./')[1].split('"')[0]
    response = client.get(f"/.cratis/event-model/{script}")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/javascript")
    assert client.get("/.cratis/event-model/assets/%2e%2e/%2e%2e/store.py").status_code == 404


def test_unknown_routes_are_not_found() -> None:
    client = TestClient(shop().asgi())
    assert client.get(f"/.cratis/event-model/{uuid.uuid4()}").status_code == 404
