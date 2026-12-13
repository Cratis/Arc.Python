# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import uuid
from typing import Any

from chronicle_library.books import BookAdded
from cratis_arc import Arc, ArcOptions
from cratis_arc.context import current_context
from cratis_arc.rehearsals import current_rehearsal
from cratis_arc_chronicle import Chronicle
from cratis_arc_chronicle.auditing import NonDefaultContextAccepted
from cratis_arc_chronicle.testing import FakeEventStores
from cratis_chronicle import DEFAULT_NAMESPACE
from starlette.testclient import TestClient

ADD_BOOK = "/api/books/add-book"


def application(stores: Any) -> Arc:
    options = ArcOptions(environment="Development", segments_to_skip=1)
    return (
        Arc("Library", packages=["chronicle_library"], options=options)
        .with_rehearsal("Staging", allow_merge=True)
        .with_rehearsal("Demo")
        .use(Chronicle(event_stores=stores))
    )


def add_book(client: TestClient, **headers: str) -> Any:
    body = {"id": str(uuid.uuid4()), "title": "Dune", "isbn": "1"}
    response = client.post(ADD_BOOK, json=body, headers=headers)
    assert response.status_code == 200, response.text
    return body["id"]


def test_the_rehearsals_are_registered_with_their_merge_setting_on_startup() -> None:
    stores = FakeEventStores()
    with TestClient(application(stores).asgi()):
        pass
    assert stores.registered_rehearsals == [(DEFAULT_NAMESPACE, "Staging", True), (DEFAULT_NAMESPACE, "Demo", False)]
    assert set(stores.namespaces) == {DEFAULT_NAMESPACE, "Default~staging", "Default~demo"}


def test_a_command_in_a_rehearsal_appends_to_the_rehearsal_event_store() -> None:
    stores = FakeEventStores()
    with TestClient(application(stores).asgi()) as client:
        in_staging = add_book(client, **{"x-cratis-rehearsal": "staging"})
        in_production = add_book(client)
    staging = stores.store("Default~staging").event_log.events
    assert [(e.context.event_source_id, e.content, e.context.rehearsal) for e in staging] == [
        (in_staging, BookAdded("Dune", "1"), "Staging")
    ]
    production = [e for e in stores.store(DEFAULT_NAMESPACE).event_log.events if isinstance(e.content, BookAdded)]
    assert [(e.context.event_source_id, e.context.rehearsal) for e in production] == [(in_production, None)]


def test_the_audit_trail_stays_in_production() -> None:
    stores = FakeEventStores()
    with TestClient(application(stores).asgi()) as client:
        add_book(client, **{"x-cratis-rehearsal": "Staging"})
    audited = [e.content for e in stores.store(DEFAULT_NAMESPACE).event_log.events]
    assert audited == [NonDefaultContextAccepted(tenant="Default", rehearsal="Staging", detail="Development")]
    assert all(
        not isinstance(e.content, NonDefaultContextAccepted) for e in stores.store("Default~staging").event_log.events
    )


def test_a_rehearsal_of_another_tenant_is_registered_on_its_first_use() -> None:
    stores = FakeEventStores()
    with TestClient(application(stores).asgi()) as client:
        tenant = {"x-cratis-tenant-id": "acme", "x-cratis-rehearsal": "Staging"}
        add_book(client, **tenant)
        add_book(client, **tenant)
    assert stores.registered_rehearsals[2:] == [("acme", "Staging", True)]
    assert len(stores.store("acme~staging").event_log.events) == 2


class RecordingStores(FakeEventStores):
    """Records what an event store is opened in: the reactors it starts run there."""

    def __init__(self) -> None:
        super().__init__()
        self.opened_in: dict[str, tuple[str | None, bool]] = {}

    async def get(self, namespace: str) -> Any:
        self.opened_in.setdefault(namespace, (current_rehearsal().name, current_context() is not None))
        return await super().get(namespace)


def test_event_stores_are_opened_in_their_rehearsal_never_in_the_request_that_opens_them() -> None:
    stores = RecordingStores()
    with TestClient(application(stores).asgi()) as client:
        add_book(client, **{"x-cratis-tenant-id": "acme", "x-cratis-rehearsal": "Demo"})
    assert stores.opened_in == {
        DEFAULT_NAMESPACE: (None, False),
        "Default~staging": ("Staging", False),
        "Default~demo": ("Demo", False),
        "acme": (None, False),
        "acme~demo": ("Demo", False),
    }


class FailingRegistration(FakeEventStores):
    def __init__(self) -> None:
        super().__init__()
        self.failures = 1

    async def get(self, namespace: str) -> Any:
        store = await super().get(namespace)
        stores = self

        class Branches:
            async def register_rehearsal(self, rehearsal: str, *, allow_merge: bool = False) -> None:
                if stores.failures:
                    stores.failures -= 1
                    raise ConnectionError("the kernel is away")
                stores.registered_rehearsals.append((namespace, rehearsal, allow_merge))

        store.branches = Branches()  # type: ignore[assignment]
        return store


def test_a_failed_registration_never_fails_the_work_and_is_tried_again() -> None:
    stores = FailingRegistration()
    with TestClient(application(stores).asgi()) as client:
        add_book(client, **{"x-cratis-rehearsal": "Staging"})
    assert stores.registered_rehearsals == [(DEFAULT_NAMESPACE, "Demo", False), (DEFAULT_NAMESPACE, "Staging", True)]
    assert len(stores.store("Default~staging").event_log.events) == 1
