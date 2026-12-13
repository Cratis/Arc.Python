# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import logging
from typing import Any

import pytest
from cratis_arc import Arc, ArcOptions, auditing
from cratis_arc.auditing import AuditAction, AuditRecord, LoggingAudit
from starlette.testclient import TestClient


class Span:
    def __init__(self) -> None:
        self.attributes: dict[str, Any] = {}
        self.events: list[tuple[str, dict[str, Any]]] = []

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def add_event(self, name: str, attributes: dict[str, Any]) -> None:
        self.events.append((name, attributes))


@pytest.fixture
def span(monkeypatch: pytest.MonkeyPatch) -> Span:
    current = Span()
    monkeypatch.setattr(auditing, "current_span", lambda: current)
    return current


def test_actions_have_the_stable_event_ids_of_arc() -> None:
    assert {a.event_name: int(a) for a in AuditAction} == {
        "RehearsalSelectionConfirmed": 9100,
        "RehearsalSelectionRefused": 9101,
        "RehearsalRevalidationRefused": 9102,
        "TenantSelectionConfirmed": 9103,
        "TenantSelectionRefused": 9104,
        "TenantRevalidationRefused": 9105,
        "NonDefaultContextAccepted": 9106,
        "AvailabilityOverridesUsed": 9107,
    }


def test_the_default_writes_a_structured_entry_in_the_audit_logger(
    caplog: pytest.LogCaptureFixture, span: Span
) -> None:
    caplog.set_level(logging.INFO, logger="audit")
    LoggingAudit().record(
        AuditRecord(AuditAction.REHEARSAL_SELECTION_REFUSED, "ada", "acme", "Staging", "none", "not-available")
    )
    entry = next(r for r in caplog.records if r.name == "audit")
    assert entry.levelno == logging.INFO
    assert (
        entry.getMessage() == "Audit RehearsalSelectionRefused: subject 'ada', tenant 'acme', rehearsal 'Staging', "
        "refusal 'not-available', none"
    )
    assert entry.audit_refusal == "not-available"  # type: ignore[attr-defined]
    assert (entry.event_id, entry.audit_action, entry.audit_rehearsal) == (  # type: ignore[attr-defined]
        9101,
        "RehearsalSelectionRefused",
        "Staging",
    )
    assert span.events == [
        (
            "cratis.audit",
            {
                "cratis.audit.action": "RehearsalSelectionRefused",
                "cratis.tenant": "acme",
                "cratis.rehearsal": "Staging",
                "cratis.audit.refusal": "not-available",
            },
        )
    ]


def test_without_opentelemetry_nothing_is_tagged() -> None:
    LoggingAudit().record(AuditRecord(AuditAction.AVAILABILITY_OVERRIDES_USED, None, None, None))
    auditing.tag_request("acme", "Staging", True)


def test_request_spans_are_tagged(span: Span) -> None:
    arc = Arc("Partners", options=ArcOptions(environment="Development")).with_rehearsal("Staging")
    client = TestClient(arc.asgi())
    client.get("/.cratis/rehearsals", headers={"x-cratis-rehearsal": "Staging", "x-cratis-tenant-id": "acme"})
    assert span.attributes == {
        "cratis.tenant": "acme",
        "cratis.rehearsal": "Staging",
        "cratis.selection.elevated": True,
    }
    client.get("/.cratis/rehearsals")
    assert span.attributes["cratis.selection.elevated"] is False
