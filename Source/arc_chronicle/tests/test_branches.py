# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import uuid
from typing import Any

import pytest
from chronicle_library.books import AddBook, BookAdded, BookId
from chronicle_library.simulations import LEASE, STARTED
from cratis_arc import Arc, ArcOptions
from cratis_arc.rehearsals import ReadModelOverlay, current_read_model_overlay
from cratis_arc.testing import Scenario, user
from cratis_arc_chronicle import (
    BranchCannotStartInABranch,
    Branches,
    BranchOfAnotherNamespace,
    Chronicle,
    branch_read_model_overlay,
    entered_branch,
)
from cratis_arc_chronicle.testing import FakeEventStores
from cratis_chronicle import DEFAULT_NAMESPACE
from cratis_chronicle.branches import Branches as ChronicleBranches
from cratis_chronicle.branches import BranchReference, BranchStatus
from starlette.testclient import TestClient


def application(stores: FakeEventStores) -> tuple[Arc, Chronicle]:
    chronicle = Chronicle(event_stores=stores)
    options = ArcOptions(environment="Development", segments_to_skip=1)
    arc = Arc("Library", packages=["chronicle_library"], options=options).with_rehearsal("Staging").use(chronicle)
    return arc, chronicle


async def started(stores: FakeEventStores) -> tuple[Arc, Chronicle]:
    arc, chronicle = application(stores)
    await chronicle.start()
    return arc, chronicle


async def test_a_branch_starts_in_the_tenant_production_namespace_with_the_application_id_lease_and_tags() -> None:
    stores = FakeEventStores()
    arc, chronicle = await started(stores)
    await stores.store(DEFAULT_NAMESPACE).event_log.append("s1", BookAdded("Dune", "1"))
    branches = Branches(chronicle, arc.context())

    branch = await branches.start("Simulation", "run-1", LEASE, tags=["pricing"])

    assert (branch.name, branch.id, branch.origin, branch.tags, branch.lease) == (
        "Simulation",
        "run-1",
        "Main",
        ("pricing",),
        LEASE,
    )
    assert branch.namespace == "Default~main~jzs5h67ivv"
    assert branch.fork_point == 0
    assert await branches.get("Simulation", "run-1") is branch
    assert await branches.get_open("Simulation") == [branch]
    assert (await branch.renew()).status == BranchStatus.ACTIVE
    assert (await branch.discard()).status == BranchStatus.DISCARDED
    assert await branches.get_open("Simulation") == []


async def test_a_branch_started_in_a_rehearsal_is_a_branch_of_the_rehearsal() -> None:
    stores = FakeEventStores()
    arc, chronicle = await started(stores)
    with arc.enter_rehearsal("staging"):
        branch = await Branches(chronicle, arc.context()).start("Simulation", "run-1", LEASE)
    assert (branch.origin, branch.namespace) == ("Staging", "Default~staging~jzs5h67ivv")
    # Branches live in the catalog of the production namespace.
    assert stores.branches == {(DEFAULT_NAMESPACE, "Simulation", "run-1"): branch}


async def test_a_branch_of_another_tenant_starts_in_its_namespace() -> None:
    stores = FakeEventStores()
    arc, chronicle = await started(stores)
    branch = await Branches(chronicle, arc.context(tenant_id="acme")).start("Simulation", "run-1", LEASE)
    assert branch.namespace.startswith("acme~main~")
    with pytest.raises(BranchOfAnotherNamespace):
        with Branches(chronicle, arc.context()).enter(branch):
            pass


async def test_work_in_a_branch_appends_to_the_branch_and_reads_through_its_overlay() -> None:
    stores = FakeEventStores()
    arc, chronicle = await started(stores)
    branches = Branches(chronicle, arc.context())
    branch = await branches.start("Simulation", "run-1", LEASE)
    scenario = Scenario(arc, principal=user("u1", "Ada"))
    book = BookId(uuid.uuid4())

    with branches.enter(branch):
        assert entered_branch() is not None
        assert current_read_model_overlay() == ReadModelOverlay.for_branch("run-1", None, None)
        assert chronicle.event_store_namespace_of(arc.context()) == branch.namespace
        result = await scenario.execute(AddBook(id=book, title="Dune", isbn="1"))
        assert result.is_success, result.to_wire()

    assert entered_branch() is None
    [event] = stores.store(branch.namespace).event_log.events
    assert event.content == BookAdded("Dune", "1")
    assert event.context.branch == BranchReference("Simulation", "run-1")
    assert event.context.rehearsal is None
    assert stores.store(DEFAULT_NAMESPACE).event_log.events == []


async def test_work_in_a_branch_cannot_start_another_branch() -> None:
    stores = FakeEventStores()
    arc, chronicle = await started(stores)
    branches = Branches(chronicle, arc.context())
    branch = await branches.start("Simulation", "run-1", LEASE)
    with branches.enter(branch):
        with pytest.raises(BranchCannotStartInABranch):
            await branches.start("Simulation", "run-2", LEASE)
        with pytest.raises(BranchCannotStartInABranch):
            await branches.start("Simulation", "run-3", LEASE, rehearsal="Staging")
    assert len(stores.branches) == 1


async def test_the_reactors_of_a_branch_event_store_are_opened_in_the_branch() -> None:
    stores = FakeEventStores()
    arc, chronicle = await started(stores)
    branches = Branches(chronicle, arc.context())
    with arc.enter_rehearsal("Staging"):
        branch = await branches.start("Simulation", "run-1", LEASE)
    seen: list[Any] = []
    original = branch.get_event_store

    async def opened() -> Any:
        seen.append((entered_branch().branch, current_read_model_overlay()))  # type: ignore[union-attr]
        return await original()

    branch.get_event_store = opened  # type: ignore[method-assign]
    store = await branches.event_store_of(branch)
    assert store.namespace == "Default~staging~jzs5h67ivv"
    assert seen == [(branch, ReadModelOverlay.for_branch("run-1", "Staging"))]
    assert entered_branch() is None


def test_the_overlay_of_a_branch_of_production_reads_production_at_the_fork_point() -> None:
    class Branch:
        id = "run-1"
        origin = "Main"
        fork_point = 41

    assert branch_read_model_overlay(Branch()) == ReadModelOverlay.for_branch("run-1", None, 41)  # type: ignore[arg-type]
    Branch.fork_point = 2**64 - 1
    assert branch_read_model_overlay(Branch()).fork_point is None  # type: ignore[arg-type]
    Branch.origin = "Staging"
    assert branch_read_model_overlay(Branch()) == ReadModelOverlay.for_branch("run-1", "Staging")  # type: ignore[arg-type]


def test_a_command_takes_branches_and_starts_one_in_the_rehearsal_of_the_request() -> None:
    stores = FakeEventStores()
    arc, _ = application(stores)
    STARTED.clear()
    with TestClient(arc.asgi()) as client:
        route = "/api/simulations/start-simulation"
        assert client.post(route, json={"simulationId": "run-1"}).status_code == 200
        response = client.post(route, json={"simulationId": "run-2"}, headers={"x-cratis-rehearsal": "Staging"})
        assert response.status_code == 200, response.text
    assert [(b.id, b.origin, tuple(b.tags)) for b in STARTED] == [
        ("run-1", "Main", ("pricing",)),
        ("run-2", "Staging", ("pricing",)),
    ]


def test_a_caller_never_selects_a_branch() -> None:
    stores = FakeEventStores()
    arc, _ = application(stores)
    with TestClient(arc.asgi()) as client:
        body = {"id": str(uuid.uuid4()), "title": "Dune", "isbn": "1"}
        response = client.post("/api/books/add-book", json=body, headers={"x-cratis-branch": "Default~main~jzs5h67ivv"})
        assert response.status_code == 200, response.text
    assert [e.context.event_source_id for e in stores.store(DEFAULT_NAMESPACE).event_log.events] == [body["id"]]
    assert "Default~main~jzs5h67ivv" not in stores.namespaces


def test_the_client_branches_resolve_to_arc_branches() -> None:
    stores = FakeEventStores()
    arc, chronicle = application(stores)
    resolved = arc.services.resolve(ChronicleBranches, arc.context())
    assert isinstance(resolved, Branches)
