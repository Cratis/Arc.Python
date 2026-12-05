# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from cratis_arc import Arc, ArcOptions
from cratis_arc.structure import within
from starlette.testclient import TestClient


def structure(environment: str = "Development") -> TestClient:
    options = ArcOptions(environment=environment, segments_to_skip=2)
    arc = Arc("Fleet", packages=["tests.availability.fleet"], options=options)
    return TestClient(arc.asgi())


def test_structure_without_availability() -> None:
    response = structure().get("/.cratis/structure")
    assert response.status_code == 200
    assert response.json() == {
        "modules": [
            {
                "name": "Fleet",
                "path": "Fleet",
                "features": [
                    {
                        "name": "Billing",
                        "path": "Fleet/Billing",
                        "features": [],
                        "slices": [
                            {
                                "name": "Pay",
                                "path": "Fleet/Billing/Pay",
                                "parts": [
                                    {
                                        "name": "PayInvoice",
                                        "fullName": "Tests.Availability.Fleet.Billing.Pay.PayInvoice",
                                        "kind": "Command",
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "name": "Vessels",
                        "path": "Fleet/Vessels",
                        "features": [],
                        "slices": [
                            {
                                "name": "Dock",
                                "path": "Fleet/Vessels/Dock",
                                "parts": [
                                    {
                                        "name": "DockVessel",
                                        "fullName": "Tests.Availability.Fleet.Vessels.Dock.DockVessel",
                                        "kind": "Command",
                                    }
                                ],
                            },
                            {
                                "name": "Listing",
                                "path": "Fleet/Vessels/Listing",
                                "parts": [
                                    {
                                        "name": "Vessel",
                                        "fullName": "Tests.Availability.Fleet.Vessels.Listing.Vessel",
                                        "kind": "ReadModel",
                                    }
                                ],
                            },
                        ],
                    },
                ],
                "slices": [],
            }
        ]
    }


def test_structure_follows_introspection_access() -> None:
    assert structure("Production").get("/.cratis/structure").status_code == 401


def test_within_is_whole_segments() -> None:
    assert within(["Fleet", "Vessels", "Dock"], "Fleet/Vessels")
    assert not within(["Fleet", "Vessels"], "Fleet/Vessel")
    assert not within(["Fleet"], "")
