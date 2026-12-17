# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import uuid
from datetime import UTC, datetime

import pytest
from chronicle_library.books import BookAdded, BookBorrowed, BookId, LendBook, LendNothing, LoanEnded, RenewLoan
from cratis_arc import Arc, ArcOptions
from cratis_arc.testing import user
from cratis_arc_chronicle import Chronicle, Schedule
from cratis_arc_chronicle.testing import CommandScenario, FakeEventStores
from cratis_chronicle import ScheduledEvent

_DUE = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def application(stores: FakeEventStores) -> Arc:
    options = ArcOptions(environment="Development", segments_to_skip=1)
    return Arc("Library", packages=["chronicle_library"], options=options).use(Chronicle(event_stores=stores))


@pytest.fixture
def stores() -> FakeEventStores:
    return FakeEventStores()


@pytest.fixture
def scenario(stores: FakeEventStores) -> CommandScenario:
    return CommandScenario(application(stores), principal=user("u1", "Ada"))


def book() -> BookId:
    return BookId(uuid.uuid4())


async def test_records_the_event_and_the_schedule_together(scenario: CommandScenario, stores: FakeEventStores) -> None:
    book_id = book()

    result = await scenario.execute(LendBook(book_id=book_id, borrower="ada", due=_DUE))

    assert result.is_success, result.to_wire()
    scenario.should_have_appended(BookBorrowed(borrower="ada"), event_source_id=book_id)
    schedules = stores.store().event_log.schedules
    assert list(schedules) == [f"loan:{book_id.value}"]
    scheduled = schedules[f"loan:{book_id.value}"]
    assert scheduled.due == _DUE
    assert scheduled.event == LoanEnded(book=str(book_id.value))
    assert scheduled.event_source_id == str(book_id.value)


async def test_an_append_with_a_schedule_uses_the_shared_concurrency_scope(scenario: CommandScenario) -> None:
    book_id = book()
    scenario.given(book_id, BookAdded(title="Dune", isbn="1"), BookBorrowed(borrower="bea"))
    renewal = RenewLoan(book_id=book_id, borrower="ada", due=_DUE, end_tail=1, borrow_tail=1)

    result = await scenario.execute(renewal)

    assert result.is_success, result.to_wire()
    scenario.should_have_appended(LoanEnded(book=str(book_id.value)), event_source_id=book_id)
    scenario.should_have_appended(BookBorrowed(borrower="ada"), event_source_id=book_id)
    assert f"loan:{book_id.value}" in scenario.store.event_log.schedules

    await scenario.execute(renewal)

    scenario.should_have_concurrency_violation()
    scenario.should_not_have_appended()


async def test_an_append_with_a_schedule_refuses_distinct_concurrency_scopes(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    result = await scenario.execute(RenewLoan(book_id=book(), borrower="ada", due=_DUE, end_tail=1, borrow_tail=2))

    assert not result.is_success
    assert [r.reason for r in result.validation_results] == ["frameworkFailure"]
    assert stores.calls == []
    scenario.should_not_have_appended()
    assert scenario.store.event_log.schedules == {}


async def test_the_schedule_is_not_reported_as_an_event_the_command_appended(scenario: CommandScenario) -> None:
    result = await scenario.execute(LendBook(book_id=book(), borrower="ada", due=_DUE))

    assert [type(event) for event in result.events] == [BookBorrowed]


async def test_a_second_command_with_the_same_key_replaces_the_pending_end(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    book_id = book()
    later = datetime(2027, 1, 15, 10, 0, tzinfo=UTC)

    await scenario.execute(LendBook(book_id=book_id, borrower="ada", due=_DUE))
    await scenario.execute(LendBook(book_id=book_id, borrower="ada", due=later))

    schedules = stores.store().event_log.schedules
    assert len(schedules) == 1
    assert schedules[f"loan:{book_id.value}"].due == later


async def test_a_refused_event_leaves_no_schedule_behind(scenario: CommandScenario, stores: FakeEventStores) -> None:
    stores.fail_next_append("The append was refused")

    result = await scenario.execute(LendBook(book_id=book(), borrower="ada", due=_DUE))

    assert not result.is_success
    assert stores.store().event_log.schedules == {}
    assert scenario.appended_events == []


async def test_a_key_used_twice_in_one_append_is_refused_and_appends_nothing(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    log = stores.store().event_log

    result = await log.append_many_with_schedules(
        "source",
        [BookBorrowed(borrower="ada")],
        [
            ScheduledEvent("k", _DUE, "source", LoanEnded(book="a")),
            ScheduledEvent("k", _DUE, "source", LoanEnded(book="b")),
        ],
    )

    assert not result.is_success
    assert result.errors[0] == "SchedulesRefused"
    assert scenario.appended_events == []
    assert log.schedules == {}


@pytest.mark.parametrize(
    ("errors", "reason"),
    [
        (("SchedulesRefused", "Scheduled append: invalid"), "schedulesRefused"),
        (("SchedulesDelivering",), "schedulesDelivering"),
    ],
)
async def test_what_the_kernel_refuses_about_a_schedule_is_told_apart(
    scenario: CommandScenario, stores: FakeEventStores, errors: tuple[str, ...], reason: str
) -> None:
    stores.fail_next_append(*errors)

    result = await scenario.execute(LendBook(book_id=book(), borrower="ada", due=_DUE))

    assert not result.is_success
    assert result.validation_results[0].reason == reason
    assert stores.store().event_log.schedules == {}


async def test_a_schedule_without_an_event_is_a_framework_failure(scenario: CommandScenario) -> None:
    result = await scenario.execute(LendNothing(book_id=book(), due=_DUE))

    assert not result.is_success
    assert result.validation_results[0].reason == "frameworkFailure"


def test_a_schedule_needs_a_key_and_an_event_type() -> None:
    with pytest.raises(ValueError, match="key"):
        Schedule("  ", _DUE, LoanEnded(book="x"))
    with pytest.raises(TypeError, match="event type"):
        Schedule("k", _DUE, object())
