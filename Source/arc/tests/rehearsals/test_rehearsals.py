# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import base64
import json
from typing import Any

import pytest
from cratis_arc import Arc, ArcOptions, Principal
from cratis_arc.auditing import AuditAction, AuditRecord
from cratis_arc.rehearsals import (
    BRANCH_HEADER,
    REHEARSAL_HEADER,
    DuplicateRehearsal,
    InvalidRehearsalName,
    OverridePermission,
    Rehearsal,
    RehearsalRefusal,
    RehearsalTrust,
    SwitchingOptions,
    current_rehearsal,
    is_valid_rehearsal_name,
    resolve_rehearsal,
)
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from .fixtures.partners.calling import CallPartner, PartnerApiOptions, PartnerClient

PACKAGE = "tests.rehearsals.fixtures"
CALL = "/api/partners/calling/call-partner"


class RecordingAudit:
    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    def record(self, record: AuditRecord) -> None:
        self.records.append(record)

    @property
    def actions(self) -> list[AuditAction]:
        return [r.action for r in self.records]


class Testers:
    """A policy: testers may select Staging only; everyone authenticated may narrow."""

    async def can_select_rehearsal(self, principal: Principal, rehearsal: Rehearsal) -> bool:
        return principal.is_in_role("Tester") and rehearsal.name == "Staging"

    def override_permission_for(self, principal: Principal) -> OverridePermission:
        return OverridePermission.NARROW


def make(environment: str = "Production", **switching: Any) -> tuple[Arc, RecordingAudit]:
    options = ArcOptions(
        environment=environment,
        segments_to_skip=3,
        trust_forwarded_identity_headers=True,
        switching=SwitchingOptions(**switching),
    )
    audit = RecordingAudit()
    arc = (
        Arc("Partners", packages=[PACKAGE], options=options)
        .with_rehearsal("Staging", description="Against partners' test systems", grants=["Preview"], suspends=["/A/B/"])
        .with_rehearsal("Demo")
        .use_audit(audit)
    )
    arc.add_rehearsal_options(PartnerApiOptions, "PartnerApi")
    arc.add_per_rehearsal(PartnerClient, "PartnerApi", lambda section: PartnerClient(section.get("BaseUrl", "")))
    return arc, audit


def principal(*roles: str, user: str = "ada") -> dict[str, str]:
    payload = {"identityProvider": "aad", "userId": user, "userDetails": user, "userRoles": list(roles), "claims": []}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


def call(client: TestClient, rehearsal: str | None = None, **headers: str) -> Any:
    sent = dict(headers)
    if rehearsal is not None:
        sent[REHEARSAL_HEADER] = rehearsal
    return client.post(CALL, json={}, headers=sent)


# -- declaring ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["Staging", "a", "A-1", "x" * 32])
def test_valid_names(name: str) -> None:
    assert is_valid_rehearsal_name(name)


@pytest.mark.parametrize("name", ["", "1st", "-a", "a_b", "a b", "x" * 33, "Production", "production", "MAIN", None])
def test_invalid_or_reserved_names(name: Any) -> None:
    assert not is_valid_rehearsal_name(name)
    with pytest.raises(InvalidRehearsalName):
        Arc("Partners").with_rehearsal(name)


def test_a_duplicate_is_refused_without_regard_to_case() -> None:
    arc = Arc("Partners").with_rehearsal("Staging")
    with pytest.raises(DuplicateRehearsal):
        arc.with_rehearsal("staging")


def test_a_declaration_is_cleaned() -> None:
    arc = Arc("Partners").with_rehearsal("Staging", grants=["Preview", " Preview ", ""], suspends=["/A/B/", "A/B"])
    staging = arc.rehearsals.get("STAGING")
    assert staging is not None
    assert (staging.grants, staging.suspends, staging.physical_name) == (("Preview",), ("A/B",), "staging")


def test_rehearsals_are_listed_for_tooling() -> None:
    arc, _ = make("Development")
    body = TestClient(arc.asgi()).get("/.cratis/rehearsals").json()
    assert body == [
        {
            "name": "Staging",
            "description": "Against partners' test systems",
            "grants": ["Preview"],
            "suspends": ["A/B"],
        },
        {"name": "Demo", "description": "", "grants": [], "suspends": []},
    ]


def test_the_listing_is_a_discovery_route_outside_development() -> None:
    client = TestClient(make()[0].asgi())
    assert client.get("/.cratis/rehearsals").status_code == 401
    assert client.get("/.cratis/rehearsals", headers=principal()).status_code == 200


# -- resolving ----------------------------------------------------------------------------------------------------


def test_production_is_the_default() -> None:
    arc, audit = make()
    body = call(TestClient(arc.asgi())).json()
    assert body["response"]["rehearsal"] is None
    assert audit.records == []


def test_development_accepts_a_declared_rehearsal_and_audits_it() -> None:
    arc, audit = make("Development")
    response = call(TestClient(arc.asgi()), "staging", **principal())
    assert response.status_code == 200
    assert response.json()["response"]["rehearsal"] == "Staging"
    assert audit.records == [
        AuditRecord(AuditAction.NON_DEFAULT_CONTEXT_ACCEPTED, "ada", "Default", "Staging", "Development")
    ]


@pytest.mark.parametrize("value", ["Unknown", "Production", "bad name", "x" * 40])
def test_a_rehearsal_that_is_not_declared_or_malformed_is_refused_even_in_development(value: str) -> None:
    response = call(TestClient(make("Development")[0].asgi()), value)
    assert response.status_code == 403


def test_a_rehearsal_header_sent_twice_is_refused() -> None:
    client = TestClient(make("Development")[0].asgi())
    response = client.post(CALL, json={}, headers=[(REHEARSAL_HEADER, "Staging"), (REHEARSAL_HEADER, "Demo")])
    assert response.status_code == 403


def test_production_refuses_a_rehearsal_while_the_application_lock_is_closed() -> None:
    assert call(TestClient(make()[0].asgi()), "Staging", **principal()).status_code == 403


def test_production_accepts_a_rehearsal_the_policy_allows() -> None:
    arc, audit = make(allow_rehearsal_switching=True, rehearsal_roles="Tester, Lead")
    client = TestClient(arc.asgi())
    assert call(client, "Staging").status_code == 403
    assert call(client, "Staging", **principal("Viewer")).status_code == 403
    response = call(client, "Staging", **principal("Lead"))
    assert response.status_code == 200
    assert response.json()["response"]["rehearsal"] == "Staging"
    assert audit.records[-1] == AuditRecord(
        AuditAction.NON_DEFAULT_CONTEXT_ACCEPTED, "ada", "Default", "Staging", "Policy"
    )


def test_a_custom_policy_decides() -> None:
    arc, _ = make(allow_rehearsal_switching=True)
    arc.use_switching_policy(Testers())
    client = TestClient(arc.asgi())
    assert call(client, "Staging", **principal("Tester")).status_code == 200
    assert call(client, "Demo", **principal("Tester")).status_code == 403
    assert call(client, "Staging", **principal()).status_code == 403


def test_the_policy_is_not_asked_while_the_lock_is_closed() -> None:
    arc, _ = make()
    arc.use_switching_policy(Testers())
    assert call(TestClient(arc.asgi()), "Staging", **principal("Tester")).status_code == 403


async def test_refusals_say_why() -> None:
    arc, _ = make(allow_rehearsal_switching=True, rehearsal_roles="Tester")
    anonymous = Principal()
    tester = Principal(id="t", roles=("Tester",), is_authenticated=True)
    reasons = [
        (await resolve_rehearsal(arc, values, [], who)).refusal
        for values, who in (([" "], anonymous), (["1x"], tester), (["Nope"], tester), (["Demo"], anonymous))
    ]
    assert reasons == [None, RehearsalRefusal.MALFORMED, RehearsalRefusal.UNDECLARED, RehearsalRefusal.NOT_PERMITTED]
    closed, _ = make()
    refused = await resolve_rehearsal(closed, ["Demo"], [], tester)
    assert refused.refusal is RehearsalRefusal.SWITCHING_NOT_ALLOWED


async def test_overrides_are_kept_with_the_permission_they_may_use() -> None:
    arc, _ = make(override_permission="narrow")
    caller = Principal(id="ada", is_authenticated=True)
    accepted = await resolve_rehearsal(arc, [], ["v1.x.y"], caller)
    assert accepted.context is not None
    assert (accepted.context.override_permission, accepted.context.trust) == (
        OverridePermission.NARROW,
        RehearsalTrust.POLICY,
    )
    dropped = await resolve_rehearsal(arc, [], ["v1.x.y"], Principal())
    assert dropped.context is not None and dropped.context.availability_overrides is None and dropped.overrides_dropped
    twice = await resolve_rehearsal(arc, [], ["a", "b"], caller)
    assert twice.context is not None and twice.context.availability_overrides is None and twice.overrides_dropped


def test_the_branch_header_is_never_read() -> None:
    body = call(TestClient(make("Development")[0].asgi()), **{BRANCH_HEADER: "anything"}).json()
    assert body["response"]["rehearsal"] is None


def test_overrides_use_is_audited() -> None:
    arc, audit = make("Development")
    call(TestClient(arc.asgi()), **{"x-cratis-availability-overrides": "v1.0123456789abcdef.AQ"})
    assert audit.records == [AuditRecord(AuditAction.AVAILABILITY_OVERRIDES_USED, None, "Default", None, "widen")]


def test_a_failing_audit_never_fails_the_request() -> None:
    class Failing:
        async def record(self, record: AuditRecord) -> None:
            raise RuntimeError("the audit trail is down")

    arc, _ = make("Development")
    arc.use_audit(Failing())
    assert call(TestClient(arc.asgi()), "Staging").status_code == 200


def test_a_refused_websocket_is_closed() -> None:
    client = TestClient(make()[0].asgi())
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/.cratis/queries/ws", headers={REHEARSAL_HEADER: "Staging"}) as socket:
            socket.receive_text()
    assert closed.value.code == 1008


async def test_in_process_work_can_run_in_a_rehearsal() -> None:
    arc, _ = make()
    result = await arc.execute(CallPartner(), arc.context(rehearsal="staging"))
    assert result.response["rehearsal"] == "Staging"
    assert current_rehearsal().is_production
    with arc.enter_rehearsal("Demo") as entered:
        assert current_rehearsal() is entered
        result = await arc.execute(CallPartner())
        assert result.response["rehearsal"] == "Demo"
    assert current_rehearsal().is_production
    with pytest.raises(KeyError):
        arc.context(rehearsal="Nope")


# -- confirming a selection ---------------------------------------------------------------------------------------

SELECTABLE = "/.cratis/rehearsals/selectable"


def test_the_confirmation_endpoint_is_not_served_until_switching_is_offered() -> None:
    assert TestClient(make()[0].asgi()).get(SELECTABLE, params={"purpose": "select"}).status_code == 404


def test_the_confirmation_endpoint_requires_an_authenticated_caller_and_a_purpose() -> None:
    client = TestClient(make(allow_rehearsal_switching=True)[0].asgi())
    assert client.get(SELECTABLE, params={"purpose": "select"}).status_code == 401
    assert client.get(SELECTABLE, headers=principal()).status_code == 400
    assert client.get(SELECTABLE, params={"purpose": "other"}, headers=principal()).status_code == 400


def test_the_confirmation_lists_what_the_caller_may_select() -> None:
    arc, _ = make(allow_rehearsal_switching=True, rehearsal_roles=["Tester"], override_permission="widen")
    client = TestClient(arc.asgi())
    response = client.get(SELECTABLE, params={"purpose": "revalidate"}, headers=principal("Tester"))
    assert response.json() == {"rehearsals": ["Staging", "Demo"], "overridePermission": "widen"}
    assert response.headers["cache-control"] == "no-store, private"
    other = client.get(SELECTABLE, params={"purpose": "revalidate"}, headers=principal("Viewer")).json()
    assert other == {"rehearsals": [], "overridePermission": "widen"}


def test_only_an_override_permission_offers_the_endpoint() -> None:
    client = TestClient(make(override_permission="narrow")[0].asgi())
    body = client.get(SELECTABLE, params={"purpose": "select"}, headers=principal()).json()
    assert body == {"rehearsals": [], "overridePermission": "narrow"}


def test_selections_are_audited_by_purpose() -> None:
    arc, audit = make(allow_rehearsal_switching=True, rehearsal_roles="Tester")
    client = TestClient(arc.asgi())
    tester, viewer = principal("Tester"), principal("Viewer", user="bob")

    def confirm(purpose: str, rehearsal: str, caller: dict[str, str]) -> None:
        params = {"purpose": purpose, "rehearsal": rehearsal}
        assert client.get(SELECTABLE, params=params, headers=caller).status_code == 200

    confirm("select", "staging", tester)
    confirm("select", "Staging", viewer)
    confirm("revalidate", "Staging", tester)
    confirm("revalidate", "Staging", viewer)
    confirm("select", "<script>", viewer)
    assert audit.records == [
        AuditRecord(AuditAction.REHEARSAL_SELECTION_CONFIRMED, "ada", "Default", "staging", "none"),
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "bob", "Default", "Staging", "none"),
        AuditRecord(AuditAction.REHEARSAL_REVALIDATION_REFUSED, "bob", "Default", "Staging", "none"),
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "bob", "Default", None, "none"),
    ]


# -- /.cratis/me --------------------------------------------------------------------------------------------------


def _details() -> dict[str, str]:
    return {"department": "Engineering"}


def with_identity(arc: Arc) -> TestClient:
    arc.set_identity_provider(_details)
    return TestClient(arc.asgi())


def test_me_reports_the_rehearsal_and_everything_selectable_in_development() -> None:
    client = with_identity(make("Development")[0])
    body = client.get("/.cratis/me", headers={**principal(), REHEARSAL_HEADER: "Demo"}).json()
    assert body["rehearsal"] == "Demo"
    assert body["switching"] == {
        "tenant": "selectable",
        "rehearsal": "selectable",
        "user": "selectable",
        "overrides": "widen",
    }
    assert body["details"] == {"department": "Engineering"}


def test_me_reports_what_production_lets_the_caller_switch() -> None:
    client = with_identity(
        make(allow_rehearsal_switching=True, rehearsal_roles="Tester", override_permission="narrow")[0]
    )
    tester = client.get("/.cratis/me", headers=principal("Tester")).json()
    assert tester["rehearsal"] is None
    assert tester["switching"] == {"tenant": "fixed", "rehearsal": "selectable", "user": "fixed", "overrides": "narrow"}
    viewer = client.get("/.cratis/me", headers=principal("Viewer")).json()
    assert viewer["switching"]["rehearsal"] == "not-allowed"


def test_me_reports_rehearsals_fixed_when_none_is_declared() -> None:
    arc = Arc("Partners", packages=[PACKAGE], options=ArcOptions(environment="Development", segments_to_skip=3))
    body = with_identity(arc).get("/.cratis/me", headers=principal()).json()
    assert body["switching"]["rehearsal"] == "fixed"
    production = Arc(
        "Partners",
        packages=[PACKAGE],
        options=ArcOptions(
            segments_to_skip=3,
            trust_forwarded_identity_headers=True,
            switching=SwitchingOptions(allow_tenant_switching=True),
        ),
    )
    switching = with_identity(production).get("/.cratis/me", headers=principal()).json()["switching"]
    assert switching == {"tenant": "selectable", "rehearsal": "fixed", "user": "fixed", "overrides": "none"}


def test_me_refuses_a_rehearsal_that_is_not_allowed() -> None:
    client = with_identity(make()[0])
    assert client.get("/.cratis/me", headers={**principal(), REHEARSAL_HEADER: "Staging"}).status_code == 403
