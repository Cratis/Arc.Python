# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import logging
from typing import Any

import pytest
from cratis_arc import Principal
from cratis_arc.rehearsals import OverridePermission, SwitchingOptions, bind_options, resolve_rehearsal
from starlette.testclient import TestClient

from .test_rehearsals import call, make, principal

SELECTABLE = "/.cratis/rehearsals/selectable"
WARNING = "Deprecated rehearsal override settings are ignored; declare overrides on the rehearsal instead"


def refusal_of(client: TestClient, *roles: str, user: str = "ada") -> Any:
    params = {"purpose": "select", "rehearsal": "Staging"}
    return client.get(SELECTABLE, params=params, headers=principal(*roles, user=user)).json()


def test_a_caller_holding_a_configured_role_is_accepted() -> None:  # S1
    arc, _ = make(allow_rehearsal_switching=True, rehearsal_roles="Ops, Auditors")
    client = TestClient(arc.asgi())
    assert call(client, "Staging", **principal("Lead", "Auditors")).status_code == 200
    assert refusal_of(client, "Lead", "Ops")["rehearsals"] == ["Staging"]


def test_a_caller_holding_no_configured_role_is_refused_and_not_listed() -> None:  # S2
    arc, audit = make(allow_rehearsal_switching=True, rehearsal_roles=["Ops"])
    client = TestClient(arc.asgi())
    response = call(client, "Staging", **principal("Lead"))
    assert (response.status_code, response.json()) == (403, {"refusal": "not-permitted"})
    assert audit.records[-1].refusal == "not-permitted"
    confirmed = refusal_of(client, "Lead")
    assert confirmed["rehearsals"] == [] and confirmed["refusal"] == "not-permitted"
    listing = client.get(SELECTABLE, params={"purpose": "revalidate"}, headers=principal("Lead")).json()
    assert listing["rehearsals"] == []


@pytest.mark.parametrize("roles", ["", " , ", (), ["", "  "]])
def test_no_usable_roles_add_no_requirement(roles: Any) -> None:  # S3
    arc, _ = make(allow_rehearsal_switching=True, rehearsal_roles=roles)
    assert call(TestClient(arc.asgi()), "Staging", **principal("Lead")).status_code == 200


def test_roles_never_open_a_rehearsal_the_gates_refuse() -> None:  # S4
    arc, _ = make(allow_rehearsal_switching=True, rehearsal_roles="Tester")
    client = TestClient(arc.asgi())
    assert call(client, "Staging", **principal("Tester", user="eve")).json() == {"refusal": "not-available"}
    assert refusal_of(client, "Tester", user="eve")["refusal"] == "not-available"


def test_a_development_host_ignores_the_roles() -> None:  # S5
    arc, _ = make("Development", allow_rehearsal_switching=True, rehearsal_roles="Ops")
    assert call(TestClient(arc.asgi()), "Staging", **principal("Viewer")).status_code == 200


@pytest.mark.parametrize("roles", ["Tester, Ops", ["Tester", "Ops"]])
def test_the_roles_bind_from_configuration(roles: Any) -> None:  # S6
    options = bind_options(SwitchingOptions, {"AllowRehearsalSwitching": True, "RehearsalRoles": roles})
    assert options.allow_rehearsal_switching is True
    assert options.rehearsal_roles == roles


def test_the_roles_bind_from_the_environment() -> None:  # S6
    from cratis_arc.rehearsals import RehearsalConfiguration

    configuration = RehearsalConfiguration.from_environment(
        {"APP_Switching__RehearsalRoles": "Tester, Ops"}, prefix="APP_"
    )
    options = bind_options(SwitchingOptions, configuration.section("Switching"))
    assert options.rehearsal_roles == "Tester, Ops"


async def test_the_legacy_override_settings_grant_nothing_and_warn_once(caplog: pytest.LogCaptureFixture) -> None:  # S7
    arc, _ = make(allow_rehearsal_switching=True, override_permission="widen", override_roles="Lead")
    with caplog.at_level(logging.WARNING):
        arc.build()
        arc.build()
    assert [r.getMessage() for r in caplog.records].count(WARNING) == 1
    lead = arc.context(principal=Principal(id="ada", roles=("Lead",), is_authenticated=True))
    arc.features["memory"].grant("Rehearsers", user="ada")
    resolved = await resolve_rehearsal(arc, ["Staging"], [], lead)
    assert resolved.context is not None
    assert resolved.context.override_permission is OverridePermission.NARROW


def test_unset_override_settings_do_not_warn(caplog: pytest.LogCaptureFixture) -> None:  # S7
    arc, _ = make(allow_rehearsal_switching=True)
    with caplog.at_level(logging.WARNING):
        arc.build()
    assert WARNING not in [r.getMessage() for r in caplog.records]
