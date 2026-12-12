# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import logging
from dataclasses import dataclass

import pytest
from cratis_arc import Arc, ArcOptions
from cratis_arc.rehearsals import REHEARSAL_HEADER, RehearsalConfiguration, bind_options
from pydantic import BaseModel
from starlette.testclient import TestClient

from .fixtures.partners.calling import PartnerApiOptions, PartnerClient

PACKAGE = "tests.rehearsals.fixtures"
CALL = "/api/partners/calling/call-partner"

VALUES = {
    "PartnerApi": {"BaseUrl": "https://api.partner.com", "Timeout": 30, "Retry": {"Count": 3, "Delay": 1}},
    "rehearsals": {
        "Staging": {"partnerapi": {"baseUrl": "https://sandbox.partner.com", "Retry": {"Count": 1}}},
        "Demo": {"Other": {"Key": "value"}},
    },
}


def test_a_rehearsal_falls_back_to_production_key_by_key() -> None:
    configuration = RehearsalConfiguration(VALUES)
    assert configuration.section("PartnerApi", "staging") == {
        "BaseUrl": "https://sandbox.partner.com",
        "Timeout": 30,
        "Retry": {"Count": 1, "Delay": 1},
    }
    assert configuration.section("PartnerApi", "Demo") == VALUES["PartnerApi"]
    assert configuration.section("PartnerApi") == VALUES["PartnerApi"]
    assert configuration.get("PartnerApi:Retry:Count", "Staging") == 1
    assert configuration.get("partnerapi:timeout", "Staging") == 30
    assert configuration.get("PartnerApi:Missing", "Staging", "fallback") == "fallback"
    assert configuration.section("Nothing", "Staging") == {}


def test_whether_a_rehearsal_has_its_own_section() -> None:
    configuration = RehearsalConfiguration(VALUES)
    assert configuration.has_own("PartnerApi", "STAGING")
    assert not configuration.has_own("PartnerApi", "Demo")


def test_configuration_from_environment_variables() -> None:
    configuration = RehearsalConfiguration.from_environment(
        {
            "APP_PartnerApi__BaseUrl": "https://api.partner.com",
            "APP_rehearsals__Staging__PartnerApi__BaseUrl": "https://sandbox.partner.com",
            "PATH": "/usr/bin",
        },
        prefix="APP_",
    )
    assert configuration.get("PartnerApi:BaseUrl", "Staging") == "https://sandbox.partner.com"
    assert configuration.get("PartnerApi:BaseUrl") == "https://api.partner.com"
    assert configuration.get("PATH") is None


class PydanticOptions(BaseModel):
    base_url: str = ""
    timeout: int = 0


class PlainOptions:
    def __init__(self, base_url: str = "", timeout: int = 0) -> None:
        self.base_url = base_url
        self.timeout = timeout


@dataclass
class DataclassOptions:
    base_url: str = ""


@pytest.mark.parametrize("options_type", [PydanticOptions, PlainOptions, PartnerApiOptions])
def test_options_bind_without_regard_to_case_or_underscores(options_type: type) -> None:
    bound = bind_options(options_type, {"BaseUrl": "https://x", "TIMEOUT": 5, "Unknown": 1})
    assert (bound.base_url, bound.timeout) == ("https://x", 5)


def make(**values: object) -> Arc:
    arc = (
        Arc("Partners", packages=[PACKAGE], options=ArcOptions(environment="Development", segments_to_skip=3))
        .with_rehearsal("Staging")
        .with_rehearsal("Demo")
        .use_configuration(values or VALUES)
    )
    arc.add_rehearsal_options(PartnerApiOptions, "PartnerApi")
    arc.add_per_rehearsal(PartnerClient, "PartnerApi", lambda section: PartnerClient(section["BaseUrl"]))
    return arc


def test_handlers_get_the_options_and_services_of_their_rehearsal() -> None:
    client = TestClient(make().asgi())
    staging = client.post(CALL, json={}, headers={REHEARSAL_HEADER: "Staging"}).json()["response"]
    assert staging == {
        "baseUrl": "https://sandbox.partner.com",
        "timeout": 30,
        "rehearsal": "Staging",
        "client": "https://sandbox.partner.com",
    }
    production = client.post(CALL, json={}).json()["response"]
    assert (production["baseUrl"], production["client"]) == ("https://api.partner.com", "https://api.partner.com")
    demo = client.post(CALL, json={}, headers={REHEARSAL_HEADER: "Demo"}).json()["response"]
    assert demo["baseUrl"] == "https://api.partner.com"


def test_one_instance_per_rehearsal() -> None:
    arc = make()
    clients = arc.per_rehearsal(PartnerClient)
    assert clients.for_rehearsal("staging") is clients.for_rehearsal("Staging")
    assert clients.for_rehearsal("Staging") is not clients.production
    with arc.enter_rehearsal("Staging"):
        assert clients.current is clients.for_rehearsal("Staging")
    with pytest.raises(KeyError):
        clients.for_rehearsal("Nope")


def test_startup_reports_rehearsals_using_production_configuration(caplog: pytest.LogCaptureFixture) -> None:
    arc = make()
    caplog.set_level(logging.INFO, logger="cratis_arc")
    with TestClient(arc.asgi()):
        pass
    reported = [r.getMessage() for r in caplog.records if "uses production's" in r.getMessage()]
    assert len(reported) == 2
    assert all("'Demo'" in message for message in reported)


def test_instances_are_closed_on_shutdown() -> None:
    arc = make()
    client = arc.per_rehearsal(PartnerClient).for_rehearsal("Staging")
    with TestClient(arc.asgi()):
        pass
    assert client.closed
