# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import base64
import json

from cratis_arc import Arc, ArcOptions
from cratis_arc.auditing import AuditAction, AuditRecord, LoggingAudit
from cratis_arc_chronicle import Chronicle, ChronicleAudit, artifacts_of
from cratis_arc_chronicle.auditing import (
    AUDIT_EVENT_TYPES,
    NonDefaultContextAccepted,
    RehearsalRevalidationRefused,
    RehearsalSelectionConfirmed,
    to_event,
)
from cratis_arc_chronicle.testing import FakeEventStores
from cratis_chronicle import DEFAULT_NAMESPACE
from cratis_chronicle.events import event_type_of
from starlette.testclient import TestClient


def application(stores: FakeEventStores, **chronicle: bool) -> Arc:
    options = ArcOptions(environment="Development", segments_to_skip=1)
    return (
        Arc("Library", packages=["chronicle_library"], options=options)
        .with_rehearsal("Staging")
        .use(Chronicle(event_stores=stores, **chronicle))
    )


def principal(user: str) -> dict[str, str]:
    payload = {"identityProvider": "aad", "userId": user, "userDetails": user, "userRoles": [], "claims": []}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


def test_every_action_has_an_event_named_like_it() -> None:
    assert {a.event_name for a in AuditAction} == {event_type_of(t).id for t in AUDIT_EVENT_TYPES.values()}
    record = AuditRecord(AuditAction.REHEARSAL_SELECTION_CONFIRMED, "ada", None, "Staging", "narrow")
    assert to_event(record) == RehearsalSelectionConfirmed(tenant="", rehearsal="Staging", detail="narrow")


def test_a_refusal_says_why() -> None:
    record = AuditRecord(AuditAction.REHEARSAL_REVALIDATION_REFUSED, "ada", "acme", "Staging", "none", "not-available")
    assert to_event(record) == RehearsalRevalidationRefused(
        tenant="acme", rehearsal="Staging", detail="none", refusal="not-available"
    )


def test_chronicle_records_with_the_default_and_appends_to_the_production_namespace() -> None:
    stores = FakeEventStores()
    arc = application(stores)
    assert isinstance(arc.audit, ChronicleAudit) and isinstance(arc.audit.inner, LoggingAudit)
    with TestClient(arc.asgi()) as client:
        response = client.get("/.cratis/rehearsals", headers={**principal("ada"), "x-cratis-rehearsal": "Staging"})
    assert response.status_code == 200
    events = stores.store(DEFAULT_NAMESPACE).event_log.events
    assert [(e.context.event_source_id, e.content) for e in events] == [
        ("ada", NonDefaultContextAccepted(tenant="Default", rehearsal="Staging", detail="Development"))
    ]


def test_an_anonymous_caller_is_the_anonymous_event_source() -> None:
    stores = FakeEventStores()
    with TestClient(application(stores).asgi()) as client:
        client.get("/.cratis/rehearsals", headers={"x-cratis-rehearsal": "Staging"})
    assert stores.appended[0].context.event_source_id == "anonymous"


def test_a_failed_append_never_fails_the_request() -> None:
    stores = FakeEventStores()
    with TestClient(application(stores).asgi()) as client:
        stores.fail_next_append("the kernel is down")
        response = client.get("/.cratis/rehearsals", headers={"x-cratis-rehearsal": "Staging"})
    assert response.status_code == 200 and stores.appended == []


def test_auditing_to_chronicle_can_be_turned_off() -> None:
    arc = application(FakeEventStores(), audit=False)
    assert isinstance(arc.audit, LoggingAudit)


def test_the_audit_events_are_registered_with_the_kernel_when_auditing() -> None:
    assert RehearsalSelectionConfirmed in artifacts_of(["chronicle_library"], audit_events=True).event_types
    assert RehearsalSelectionConfirmed not in artifacts_of(["chronicle_library"]).event_types
