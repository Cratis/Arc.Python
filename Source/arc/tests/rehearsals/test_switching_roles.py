# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import logging
from typing import Any

import pytest
from cratis_arc import Arc, ArcOptions, Principal
from cratis_arc.forwarded_identity_v2 import InvalidForwardedIdentityV2Configuration
from cratis_arc.rehearsals import (
    OverridePermission,
    RehearsalRefusal,
    SwitchingOptions,
    bind_options,
    resolve_rehearsal,
)
from cratis_arc.rehearsals.switching import InvalidSwitchingConfiguration
from starlette.testclient import TestClient

from .test_rehearsals import PACKAGE, call, make, principal, with_identity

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
    assert (response.status_code, response.json()) == (403, {"refusal": "forbidden"})
    assert audit.records[-1].refusal == "forbidden"
    confirmed = refusal_of(client, "Lead")
    assert confirmed["rehearsals"] == [] and confirmed["refusal"] == "forbidden"
    listing = client.get(SELECTABLE, params={"purpose": "revalidate"}, headers=principal("Lead")).json()
    assert listing["rehearsals"] == []


@pytest.mark.parametrize("roles", [None, 5, ("Ops", 3), "DataOps", {"Ops": True}])
async def test_missing_or_malformed_principal_roles_refuse_selection(roles: Any) -> None:
    options = ArcOptions(
        environment="Production", switching=SwitchingOptions(allow_rehearsal_switching=True, rehearsal_roles="Ops")
    )
    arc = Arc(options=options).with_rehearsal("Staging", authorize=lambda: True)
    context = arc.context(principal=Principal(id="ada", roles=roles, is_authenticated=True))

    resolved = await resolve_rehearsal(arc, ["Staging"], [], context)

    assert resolved.refusal is RehearsalRefusal.NOT_PERMITTED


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


def test_a_null_rehearsal_roles_is_unset() -> None:
    arc, _ = make(allow_rehearsal_switching=True, rehearsal_roles=None)
    client = with_identity(arc)
    assert call(client, "Staging", **principal("Lead")).status_code == 200
    assert refusal_of(client, "Lead")["rehearsals"] == ["Staging"]
    me = client.get("/.cratis/me", headers=principal("Lead"))
    assert me.status_code == 200 and me.json()["switching"]["rehearsal"] == "selectable"


@pytest.mark.parametrize("setting", ["override_roles", "override_permission"])
def test_a_null_override_setting_is_unset_and_does_not_warn(setting: str, caplog: pytest.LogCaptureFixture) -> None:
    arc, _ = make(allow_rehearsal_switching=True, **{setting: None})
    with caplog.at_level(logging.WARNING):
        arc.build()
    assert WARNING not in [r.getMessage() for r in caplog.records]
    assert call(TestClient(arc.asgi()), "Staging", **principal("Lead")).status_code == 200


def test_null_settings_bind_as_unset() -> None:
    section = {"RehearsalRoles": None, "OverrideRoles": None, "OverridePermission": None}
    options = bind_options(SwitchingOptions, {"AllowRehearsalSwitching": True, **section})
    assert (options.rehearsal_roles, options.override_roles, options.override_permission) == (None, None, None)


@pytest.mark.parametrize(
    "value",
    [
        5,
        {"a": "b"},
        ["Ops", 3],
        ["Ops", None],
        set(),
        {"Ops"},
        frozenset({" "}),
        b"Ops",
        bytearray(b"Ops"),
        memoryview(b"x"),
    ],
)
def test_malformed_rehearsal_roles_are_refused_at_build(value: Any) -> None:
    arc, _ = make(allow_rehearsal_switching=True, rehearsal_roles=value)
    with pytest.raises(InvalidSwitchingConfiguration):
        arc.build()


def test_retry_in_production_does_not_keep_development_authentication() -> None:
    options = ArcOptions(environment="Development")
    options.switching.rehearsal_roles = ["Ops", 3]  # type: ignore[list-item]
    arc = Arc(packages=[PACKAGE], options=options)
    with pytest.raises(InvalidSwitchingConfiguration):
        arc.build()

    options.environment = "Production"
    options.switching.rehearsal_roles = ["Ops"]
    arc.build()

    assert not arc.authentication_handlers


@pytest.mark.parametrize("value", [5, {"a": "b"}, ["Lead", 3], set(), b"Lead"])
def test_malformed_override_roles_grant_nothing_and_do_not_stop_the_build(value: Any) -> None:
    arc, _ = make(allow_rehearsal_switching=True, override_roles=value)
    arc.build()
    assert call(TestClient(arc.asgi()), "Staging", **principal("Lead")).status_code == 200


@pytest.mark.parametrize("value", ["sideways", 7])
def test_an_unreadable_override_permission_is_reported_in_one_warning(
    value: Any, caplog: pytest.LogCaptureFixture
) -> None:
    arc, _ = make(allow_rehearsal_switching=True, override_permission=value)
    with caplog.at_level(logging.WARNING, logger="cratis_arc.rehearsals"):
        arc.build()
        arc.build()
    assert len([r for r in caplog.records if "override" in r.getMessage().lower()]) == 1


@pytest.mark.parametrize("value", ["", "  ", "none", "None"])
def test_an_empty_or_none_override_permission_is_unset(value: str, caplog: pytest.LogCaptureFixture) -> None:
    arc, _ = make(allow_rehearsal_switching=True, override_permission=value)
    with caplog.at_level(logging.WARNING, logger="cratis_arc.rehearsals"):
        arc.build()
    assert [r for r in caplog.records if "override" in r.getMessage().lower()] == []


@pytest.mark.parametrize("value", [5, {"a": "b"}, ["Ops", 3], {"Ops"}, b"Ops"])
def test_roles_made_malformed_after_the_build_refuse_every_selection(value: Any) -> None:
    arc, _ = make(allow_rehearsal_switching=True)
    client = with_identity(arc)
    assert call(client, "Staging", **principal("Lead")).status_code == 200
    arc.options.switching.rehearsal_roles = value
    response = call(client, "Staging", **principal("Lead", "Ops"))
    assert (response.status_code, response.json()) == (403, {"refusal": "forbidden"})
    confirmed = refusal_of(client, "Lead", "Ops")
    assert confirmed["rehearsals"] == [] and confirmed["refusal"] == "forbidden"
    listing = client.get(SELECTABLE, params={"purpose": "revalidate"}, headers=principal("Lead", "Ops"))
    assert (listing.status_code, listing.json()["rehearsals"]) == (200, [])
    me = client.get("/.cratis/me", headers=principal("Lead", "Ops"))
    assert me.status_code == 200 and me.json()["switching"]["rehearsal"] == "not-allowed"


def test_a_build_that_fails_later_and_is_retried_warns_once(caplog: pytest.LogCaptureFixture) -> None:
    arc, _ = make(allow_rehearsal_switching=True, override_permission="widen")
    arc.options.forwarded_identity_v2 = object()  # type: ignore[assignment]
    with caplog.at_level(logging.WARNING):
        with pytest.raises(InvalidForwardedIdentityV2Configuration):
            arc.build()
        arc.options.forwarded_identity_v2 = None
        arc.build()
        arc.build()
    assert [r.getMessage() for r in caplog.records].count(WARNING) == 1
