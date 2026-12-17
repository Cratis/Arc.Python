# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import base64
import json
from typing import Any

import pytest
from cratis_arc import Arc, ArcContext, ArcOptions, Principal
from cratis_arc.auditing import AuditAction, AuditRecord
from cratis_arc.availability import AvailabilityExtension, InMemoryAvailability
from cratis_arc.availability.definition import Availability
from cratis_arc.rehearsals import (
    BRANCH_HEADER,
    EXPECTED_REHEARSAL_HEADER,
    REHEARSAL_HEADER,
    DuplicateRehearsal,
    InvalidRehearsalName,
    OverridePermission,
    Rehearsal,
    RehearsalAccess,
    RehearsalOverrides,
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


class OnlyStaging:
    """A custom switching policy: rehearsal_users may select Staging only and narrow inside it."""

    async def access_to(self, context: ArcContext, rehearsal: Rehearsal) -> RehearsalAccess:
        allowed = context.principal.is_in_role("Tester") and rehearsal.name == "Staging"
        return RehearsalAccess.SELECTABLE if allowed else RehearsalAccess.FORBIDDEN

    def override_permission_for(self, context: ArcContext, rehearsal: Rehearsal) -> OverridePermission:
        return OverridePermission.NARROW


def rehearsal_users(principal: Principal) -> bool:
    """The RehearsalUsers policy: rehearsal_users and leads."""
    return principal.is_in_role("Tester") or principal.is_in_role("Lead")


def make(environment: str = "Production", **switching: Any) -> tuple[Arc, RecordingAudit]:
    """Staging is available for Rehearsers and authorized by RehearsalUsers, and lets Rehearsers who are rehearsal_users
    narrow; Demo declares no gate, so nobody may select it outside Development."""
    options = ArcOptions(
        environment=environment,
        segments_to_skip=3,
        trust_forwarded_identity_headers=True,
        switching=SwitchingOptions(**switching),
    )
    audit = RecordingAudit()
    memory = InMemoryAvailability()
    memory.grant("Rehearsers", user="ada")
    memory.grant("Rehearsers", user="bob")
    arc = (
        Arc("Partners", packages=[PACKAGE], options=options)
        .use(
            AvailabilityExtension(
                definition=Availability().audience("Rehearsers").audience("Preview"),
                audience_source=memory,
                suspension_source=memory,
            )
        )
        .add_policy("RehearsalUsers", rehearsal_users)
        .with_rehearsal(
            "Staging",
            description="Against partners' test systems",
            available_for="Rehearsers",
            authorize="RehearsalUsers",
            overrides=RehearsalOverrides.allow("narrow", available_for="Rehearsers", authorize="RehearsalUsers"),
            grants=["Preview"],
            suspends=["/A/B/"],
        )
        .with_rehearsal("Demo")
        .use_audit(audit)
    )
    arc.features["memory"] = memory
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
            "access": "selectable",
        },
        {"name": "Demo", "description": "", "grants": [], "suspends": [], "access": "selectable"},
    ]


def test_the_listing_says_who_to_ask_for_each_rehearsal() -> None:
    client = TestClient(make(allow_rehearsal_switching=True)[0].asgi())

    def access(*roles: str, user: str = "ada") -> list[str]:
        listed = client.get("/.cratis/rehearsals", headers=principal(*roles, user=user))
        assert listed.headers["cache-control"] == "no-store, private"
        return [r["access"] for r in listed.json()]

    assert access("Tester") == ["selectable", "forbidden"]
    assert access("Viewer") == ["forbidden", "forbidden"]
    assert access("Tester", user="eve") == ["not-available", "forbidden"]
    closed = TestClient(make()[0].asgi())
    assert [r["access"] for r in closed.get("/.cratis/rehearsals", headers=principal("Tester")).json()] == [
        "forbidden",
        "forbidden",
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


def test_production_accepts_a_rehearsal_available_to_a_caller_it_authorizes() -> None:
    arc, audit = make(allow_rehearsal_switching=True)
    client = TestClient(arc.asgi())
    assert call(client, "Staging").status_code == 403
    assert call(client, "Staging", **principal("Viewer")).status_code == 403
    response = call(client, "Staging", **principal("Lead"))
    assert response.status_code == 200
    assert response.json()["response"]["rehearsal"] == "Staging"
    assert audit.records[-1] == AuditRecord(
        AuditAction.NON_DEFAULT_CONTEXT_ACCEPTED, "ada", "Default", "Staging", "Policy"
    )


def test_a_refused_rehearsal_says_who_to_ask() -> None:
    arc, audit = make(allow_rehearsal_switching=True)
    client = TestClient(arc.asgi())
    not_available = call(client, "Staging", **principal("Tester", user="eve"))
    assert (not_available.status_code, not_available.json()) == (403, {"refusal": "not-available"})
    forbidden = call(client, "Staging", **principal("Viewer"))
    assert (forbidden.status_code, forbidden.json()) == (403, {"refusal": "forbidden"})
    assert call(client, "Demo", **principal("Tester")).json() == {"refusal": "forbidden"}
    assert call(client, "Nope", **principal("Tester")).json() == {"refusal": "undeclared"}
    assert call(TestClient(make()[0].asgi()), "Staging", **principal("Tester")).json() == {
        "refusal": "switching-not-allowed"
    }
    assert audit.records == [
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "eve", "Default", "Staging", refusal="not-available"),
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "ada", "Default", "Staging", refusal="forbidden"),
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "ada", "Default", "Demo", refusal="forbidden"),
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "ada", "Default", "Nope", refusal="undeclared"),
    ]


def test_an_anonymous_or_malformed_refusal_is_not_audited() -> None:
    arc, audit = make(allow_rehearsal_switching=True)
    client = TestClient(arc.asgi())
    assert call(client, "Staging").json() == {"refusal": "forbidden"}
    assert call(client, "<script>", **principal("Tester")).json() == {"refusal": "undeclared"}
    assert audit.records == []


def test_a_rehearsal_cannot_grant_access_to_itself() -> None:
    arc, _ = make(allow_rehearsal_switching=True)
    memory = arc.features["memory"]
    memory.grant("Rehearsers", rehearsal="Staging")
    arc.with_rehearsal("Preview", available_for="Preview", grants=["Preview"])
    client = TestClient(arc.asgi())
    assert call(client, "Staging", **principal("Tester", user="eve")).json() == {"refusal": "not-available"}
    assert call(client, "Preview", **principal("Tester", user="eve")).json() == {"refusal": "not-available"}
    memory.grant("Preview", user="eve")
    assert call(client, "Preview", **principal(user="eve")).status_code == 200


def test_availability_alone_still_needs_an_authenticated_caller() -> None:
    arc, _ = make(allow_rehearsal_switching=True)
    arc.features["memory"].grant("Rehearsers")
    arc.with_rehearsal("Open", available_for="Rehearsers")
    client = TestClient(arc.asgi())
    assert call(client, "Open").json() == {"refusal": "forbidden"}
    assert call(client, "Open", **principal(user="eve")).status_code == 200


def without_availability() -> Arc:
    arc = Arc(
        "Partners",
        packages=[PACKAGE],
        options=ArcOptions(
            segments_to_skip=3,
            trust_forwarded_identity_headers=True,
            switching=SwitchingOptions(allow_rehearsal_switching=True),
        ),
    )
    arc.add_rehearsal_options(PartnerApiOptions, "PartnerApi")
    arc.add_per_rehearsal(PartnerClient, "PartnerApi", lambda section: PartnerClient(section.get("BaseUrl", "")))
    return arc


def test_a_policy_alone_decides_without_availability() -> None:
    arc = without_availability().with_rehearsal("Staging", authorize=rehearsal_users)
    client = TestClient(arc.asgi())
    assert call(client, "Staging", **principal("Tester")).status_code == 200
    assert call(client, "Staging", **principal()).json() == {"refusal": "forbidden"}


def test_availability_without_the_availability_extension_allows_nobody() -> None:
    arc = without_availability().with_rehearsal("Staging", available_for="Rehearsers")
    assert call(TestClient(arc.asgi()), "Staging", **principal()).json() == {"refusal": "not-available"}


def test_a_policy_that_is_not_added_or_fails_allows_nobody() -> None:
    def failing() -> bool:
        raise RuntimeError("the directory is down")

    arc, _ = make(allow_rehearsal_switching=True)
    arc.with_rehearsal("Missing", authorize="NotAdded").with_rehearsal("Failing", authorize=failing)
    client = TestClient(arc.asgi())
    assert call(client, "Missing", **principal("Tester")).json() == {"refusal": "forbidden"}
    assert call(client, "Failing", **principal("Tester")).json() == {"refusal": "forbidden"}


def test_a_custom_policy_decides() -> None:
    arc, _ = make(allow_rehearsal_switching=True)
    arc.use_switching_policy(OnlyStaging())
    client = TestClient(arc.asgi())
    assert call(client, "Staging", **principal("Tester")).status_code == 200
    assert call(client, "Demo", **principal("Tester")).status_code == 403
    assert call(client, "Staging", **principal()).status_code == 403


def test_the_policy_is_not_asked_while_the_lock_is_closed() -> None:
    arc, _ = make()
    arc.use_switching_policy(OnlyStaging())
    assert call(TestClient(arc.asgi()), "Staging", **principal("Tester")).status_code == 403


def context_of(arc: Arc, principal: Principal) -> ArcContext:
    return arc.context(principal=principal)


async def test_refusals_say_why() -> None:
    arc, _ = make(allow_rehearsal_switching=True)
    anonymous = context_of(arc, Principal())
    tester = context_of(arc, Principal(id="ada", roles=("Tester",), is_authenticated=True))
    outsider = context_of(arc, Principal(id="eve", roles=("Tester",), is_authenticated=True))
    reasons = [
        (await resolve_rehearsal(arc, values, [], who)).refusal
        for values, who in (
            ([" "], anonymous),
            (["1x"], tester),
            (["Nope"], tester),
            (["Demo"], tester),
            (["Staging"], anonymous),
            (["Staging"], outsider),
        )
    ]
    assert reasons == [
        None,
        RehearsalRefusal.MALFORMED,
        RehearsalRefusal.UNDECLARED,
        RehearsalRefusal.NOT_PERMITTED,
        RehearsalRefusal.NOT_PERMITTED,
        RehearsalRefusal.NOT_AVAILABLE,
    ]
    assert [r.wire for r in RehearsalRefusal] == [
        "undeclared",
        "undeclared",
        "switching-not-allowed",
        "forbidden",
        "not-available",
        "not-proven",
    ]
    closed, _ = make()
    refused = await resolve_rehearsal(closed, ["Staging"], [], context_of(closed, tester.principal))
    assert refused.refusal is RehearsalRefusal.SWITCHING_NOT_ALLOWED


async def test_overrides_apply_only_inside_a_rehearsal_that_allows_the_caller() -> None:
    arc, _ = make(allow_rehearsal_switching=True)
    tester = context_of(arc, Principal(id="ada", roles=("Tester",), is_authenticated=True))
    accepted = await resolve_rehearsal(arc, ["Staging"], ["v1.x.y"], tester)
    assert accepted.context is not None
    assert (accepted.context.override_permission, accepted.context.trust, accepted.context.availability_overrides) == (
        OverridePermission.NARROW,
        RehearsalTrust.POLICY,
        "v1.x.y",
    )
    production = await resolve_rehearsal(arc, [], ["v1.x.y"], tester)
    assert production.context is not None and production.context.availability_overrides is None
    assert production.overrides_dropped and production.context.trust is RehearsalTrust.DEFAULT
    arc.features["memory"].grant("Rehearsers", user="lee")
    lead = context_of(arc, Principal(id="lee", roles=("Lead",), is_authenticated=True))
    assert (await resolve_rehearsal(arc, ["Staging"], [], lead)).context is not None
    arc.with_rehearsal("Plain", authorize=rehearsal_users)
    plain = await resolve_rehearsal(arc, ["Plain"], ["v1.x.y"], tester)
    assert plain.context is not None and plain.context.availability_overrides is None and plain.overrides_dropped
    twice = await resolve_rehearsal(arc, ["Staging"], ["a", "b"], tester)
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


# -- expecting a rehearsal ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("environment", "rehearsal", "expected"),
    [
        ("Development", "Staging", "staging"),
        ("Development", "Staging", " STAGING "),
        ("Production", None, "production"),
        ("Production", None, "Production"),
    ],
)
def test_a_request_runs_when_it_expects_the_rehearsal_it_runs_in(
    environment: str, rehearsal: str | None, expected: str
) -> None:
    response = call(TestClient(make(environment)[0].asgi()), rehearsal, **{EXPECTED_REHEARSAL_HEADER: expected})
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("environment", "rehearsal", "expected", "effective"),
    [
        ("Development", "Staging", "Demo", "Staging"),
        ("Development", "Staging", "production", "Staging"),
        ("Production", None, "Staging", "production"),
        ("Production", None, "", "production"),
    ],
)
def test_a_request_that_expects_another_rehearsal_is_refused_before_it_runs(
    environment: str, rehearsal: str | None, expected: str, effective: str
) -> None:
    arc, audit = make(environment)
    response = call(TestClient(arc.asgi()), rehearsal, **{EXPECTED_REHEARSAL_HEADER: expected})
    assert response.status_code == 409
    assert response.json() == {"refusal": "rehearsal-mismatch", "effective": effective}
    assert audit.records == []


def test_an_expected_rehearsal_sent_twice_is_refused() -> None:
    client = TestClient(make()[0].asgi())
    headers = [(EXPECTED_REHEARSAL_HEADER, "production"), (EXPECTED_REHEARSAL_HEADER, "production")]
    response = client.post(CALL, json={}, headers=headers)
    assert response.status_code == 409


def test_a_refused_rehearsal_is_refused_before_its_expectation_is_checked() -> None:
    response = call(TestClient(make()[0].asgi()), "Staging", **{EXPECTED_REHEARSAL_HEADER: "Demo"}, **principal())
    assert response.status_code == 403


def test_the_expected_rehearsal_never_selects_one() -> None:
    arc, _ = make("Development")
    response = call(TestClient(arc.asgi()), **{EXPECTED_REHEARSAL_HEADER: "Staging"})
    assert response.status_code == 409
    assert response.json()["effective"] == "production"


def test_a_websocket_that_expects_another_rehearsal_is_closed() -> None:
    client = TestClient(make()[0].asgi())
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/.cratis/queries/ws", headers={EXPECTED_REHEARSAL_HEADER: "Staging"}) as socket:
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
    arc, _ = make(allow_rehearsal_switching=True)
    client = TestClient(arc.asgi())
    response = client.get(SELECTABLE, params={"purpose": "revalidate"}, headers=principal("Tester"))
    assert response.json() == {"rehearsals": ["Staging"], "overridePermission": "none"}
    assert response.headers["cache-control"] == "no-store, private"
    other = client.get(SELECTABLE, params={"purpose": "revalidate"}, headers=principal("Viewer")).json()
    assert other == {"rehearsals": [], "overridePermission": "none"}


def test_the_confirmation_gives_the_permission_or_the_refusal_for_the_rehearsal_asked_about() -> None:
    client = TestClient(make(allow_rehearsal_switching=True)[0].asgi())

    def confirm(rehearsal: str, *roles: str, user: str = "ada") -> Any:
        params = {"purpose": "select", "rehearsal": rehearsal}
        return client.get(SELECTABLE, params=params, headers=principal(*roles, user=user)).json()

    assert confirm("staging", "Tester") == {"rehearsals": ["Staging"], "overridePermission": "narrow"}
    assert confirm("Staging", "Tester", user="eve") == {
        "rehearsals": [],
        "overridePermission": "none",
        "refusal": "not-available",
    }
    assert confirm("Staging", "Viewer")["refusal"] == "forbidden"
    assert confirm("Demo", "Tester")["refusal"] == "forbidden"
    assert confirm("Nope", "Tester")["refusal"] == "undeclared"
    assert confirm("<script>", "Tester")["refusal"] == "undeclared"


def test_selections_are_audited_by_purpose() -> None:
    arc, audit = make(allow_rehearsal_switching=True)
    client = TestClient(arc.asgi())
    tester, viewer, outsider = principal("Tester"), principal("Viewer", user="bob"), principal("Tester", user="eve")

    def confirm(purpose: str, rehearsal: str, caller: dict[str, str]) -> None:
        params = {"purpose": purpose, "rehearsal": rehearsal}
        assert client.get(SELECTABLE, params=params, headers=caller).status_code == 200

    confirm("select", "staging", tester)
    confirm("select", "Staging", viewer)
    confirm("revalidate", "Staging", tester)
    confirm("revalidate", "Staging", outsider)
    confirm("select", "<script>", viewer)
    assert audit.records == [
        AuditRecord(AuditAction.REHEARSAL_SELECTION_CONFIRMED, "ada", "Default", "staging", "narrow"),
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "bob", "Default", "Staging", "none", "forbidden"),
        AuditRecord(AuditAction.REHEARSAL_REVALIDATION_REFUSED, "eve", "Default", "Staging", "none", "not-available"),
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "bob", "Default", None, "none", "undeclared"),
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
    client = with_identity(make(allow_rehearsal_switching=True)[0])
    tester = client.get("/.cratis/me", headers=principal("Tester")).json()
    assert tester["rehearsal"] is None
    assert tester["switching"] == {"tenant": "fixed", "rehearsal": "selectable", "user": "fixed", "overrides": "none"}
    staging = client.get("/.cratis/me", headers={**principal("Tester"), REHEARSAL_HEADER: "Staging"}).json()
    assert (staging["rehearsal"], staging["switching"]["overrides"]) == ("Staging", "narrow")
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
    refused = client.get("/.cratis/me", headers={**principal(), REHEARSAL_HEADER: "Staging"})
    assert (refused.status_code, refused.json()) == (403, {"refusal": "switching-not-allowed"})
    assert refused.headers["cache-control"] == "no-store, private"
