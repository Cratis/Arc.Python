# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import uuid
from dataclasses import replace
from typing import Any

import pytest
from chronicle_library.books import (
    AddBook,
    BookAdded,
    BookBorrowed,
    BookHistory,
    BookId,
    BookLoans,
    BookShelved,
    BorrowBook,
    BorrowExistingBook,
    BorrowMaybeKeyedBook,
    BorrowTextKeyedBook,
    LoanPeek,
    PeekAtLoansLater,
    PeekAtLoansWhileBorrowing,
    RegisterBook,
    ShelfFilled,
    ShelveBook,
    Unkeyed,
    WatchLoansWhileBorrowing,
)
from cratis_arc import Arc, ArcOptions
from cratis_arc.testing import user
from cratis_arc_chronicle import Chronicle
from cratis_arc_chronicle.testing import CommandScenario, FakeEventStores
from cratis_chronicle import DEFAULT_NAMESPACE
from cratis_chronicle.events import Identity
from starlette.testclient import TestClient


def application(event_stores: FakeEventStores | None = None) -> Arc:
    options = ArcOptions(environment="Development", segments_to_skip=1)
    return Arc("Library", packages=["chronicle_library"], options=options).use(
        Chronicle(event_stores=event_stores or FakeEventStores())
    )


@pytest.fixture
def stores() -> FakeEventStores:
    return FakeEventStores()


@pytest.fixture
def scenario(stores: FakeEventStores) -> CommandScenario:
    return CommandScenario(application(stores), principal=user("u1", "Ada"))


def book() -> BookId:
    return BookId(uuid.uuid4())


async def test_appends_for_the_key_with_correlation_identity_and_causation(scenario: CommandScenario) -> None:
    book_id = book()
    scenario.given(book_id, BookAdded("Dune", "1"))
    scenario.given_read_model(BookLoans, book_id, BookLoans(title="Dune"))

    result = await scenario.execute(BorrowBook(book_id=book_id, borrower="ada"))

    assert result.is_success, result.to_wire()
    appended = scenario.should_have_appended(BookBorrowed("ada"), event_source_id=book_id)
    assert appended.context.correlation_id == result.correlation_id
    assert appended.context.caused_by is not None and appended.context.caused_by.subject == "u1"
    assert appended.context.causation[-1].type == "Command"
    assert appended.context.causation[-1].properties["commandType"] == "BorrowBook"
    assert result.events == [BookBorrowed("ada")]
    assert "response" not in result.to_wire()


async def test_an_actor_on_behalf_of_the_caller_is_recorded_as_the_cause_on_behalf_of_the_caller(
    stores: FakeEventStores,
) -> None:
    represented = replace(user("user-id", "User"), actor=user("support-person-id", "Support"))
    scenario = CommandScenario(application(stores), principal=represented)
    book_id = book()

    await scenario.execute(AddBook(id=book_id, title="Dune", isbn="1"))

    appended = scenario.should_have_appended(BookAdded("Dune", "1"), event_source_id=book_id)
    assert appended.context.caused_by == Identity(
        subject="support-person-id",
        name="Support",
        user_name="Support",
        on_behalf_of=Identity(subject="user-id", name="User", user_name="User"),
    )


async def test_a_concept_id_field_is_the_event_source(scenario: CommandScenario) -> None:
    book_id = book()
    await scenario.execute(AddBook(id=book_id, title="Dune", isbn="1"))
    scenario.should_have_appended(BookAdded, event_source_id=book_id)


async def test_a_returned_id_is_the_event_source_and_the_response(scenario: CommandScenario) -> None:
    result = await scenario.execute(RegisterBook(title="Dune"))

    assert result.is_success, result.to_wire()
    returned = result.to_wire()["response"]
    scenario.should_have_appended(BookAdded("Dune", ""), event_source_id=returned)


async def test_events_are_left_out_of_the_described_response() -> None:
    arc = application().build()
    assert arc.command_for(BorrowBook).response is None
    assert arc.command_for(RegisterBook).response is not None


async def test_consecutive_events_for_one_source_append_together(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    book_id = book()
    result = await scenario.execute(ShelveBook(book=book_id, shelf="sci-fi"))

    assert result.is_success, result.to_wire()
    assert stores.calls == [
        (str(book_id), [BookShelved("sci-fi"), BookShelved("SCI-FI")]),
        ("sci-fi", [ShelfFilled(str(book_id))]),
    ]
    assert scenario.appended_events == [BookShelved("sci-fi"), BookShelved("SCI-FI"), ShelfFilled(str(book_id))]


async def test_the_tenant_selects_the_namespace(stores: FakeEventStores) -> None:
    tenant = CommandScenario(application(stores), tenant_id="acme")
    await tenant.execute(AddBook(id=book(), title="Dune", isbn="1"))
    default = CommandScenario(application(stores))
    await default.execute(AddBook(id=book(), title="Emma", isbn="2"))

    assert [e.content.title for e in stores.store("acme").event_log.events] == ["Dune"]
    assert [e.content.title for e in stores.store(DEFAULT_NAMESPACE).event_log.events] == ["Emma"]


async def test_a_constraint_violation_is_a_validation_result(stores: FakeEventStores) -> None:
    stores.unique("unique-isbn", BookAdded, "isbn", message="The ISBN is taken")
    client = TestClient(application(stores).asgi())
    route = "/api/books/add-book"
    assert client.post(route, json={"id": str(uuid.uuid4()), "title": "Dune", "isbn": "1"}).status_code == 200

    response = client.post(route, json={"id": str(uuid.uuid4()), "title": "Dune", "isbn": "1"})

    assert response.status_code == 400
    [result] = response.json()["validationResults"]
    assert result["reason"] == "constraintViolation"
    assert result["reasonDetail"] == "unique-isbn"
    assert result["members"] == ["isbn"]
    assert result["message"] == "The ISBN is taken"


async def test_a_concurrency_violation_is_a_validation_result(scenario: CommandScenario) -> None:
    scenario.given("sci-fi", ShelfFilled("old"), ShelfFilled("older"))

    await scenario.execute(ShelveBook(book=book(), shelf="sci-fi", shelf_tail=0))

    scenario.should_have_concurrency_violation()
    [result] = scenario.result.validation_results  # type: ignore[union-attr]
    assert result.state == {"eventSourceId": "sci-fi", "expectedSequenceNumber": 0, "actualSequenceNumber": 1}


async def test_an_append_error_is_a_framework_failure(scenario: CommandScenario, stores: FakeEventStores) -> None:
    stores.fail_next_append("disk full")
    result = await scenario.execute(AddBook(id=book(), title="Dune", isbn="1"))

    assert [(r.reason, r.message) for r in result.validation_results] == [("frameworkFailure", "disk full")]
    assert result.events == [] or not result.is_success
    scenario.should_not_have_appended()


async def test_an_event_without_an_event_source_is_refused(scenario: CommandScenario) -> None:
    result = await scenario.execute(Unkeyed(title="Dune"))

    assert result.validation_results[0].reason == "frameworkFailure"
    scenario.should_not_have_appended()


async def test_a_command_reads_the_read_model_of_its_key(scenario: CommandScenario) -> None:
    book_id = book()
    scenario.given_read_model(BookLoans, book_id, BookLoans(title="Dune", on_loan=True))

    on_loan = await scenario.execute(BorrowBook(book_id=book_id, borrower="ada"))
    missing = await scenario.execute(BorrowBook(book_id=book(), borrower="ada"))

    assert on_loan.validation_results[0].message == "The book is on loan"
    assert missing.validation_results[0].message == "The book does not exist"
    scenario.should_not_have_appended()


async def test_a_required_read_model_that_does_not_exist_is_a_missing_dependency(scenario: CommandScenario) -> None:
    result = await scenario.execute(BorrowExistingBook(book_id=book()))
    assert [r.reason for r in result.validation_results] == ["dependencyUnavailable"]


async def test_an_optional_read_model_without_a_key_is_a_missing_dependency(scenario: CommandScenario) -> None:
    result = await scenario.execute(BorrowMaybeKeyedBook(book_id=None))

    assert [r.reason for r in result.validation_results] == ["dependencyUnavailable"]
    scenario.should_not_have_appended()


@pytest.mark.parametrize("key", ["", "   "])
async def test_an_optional_read_model_with_a_blank_key_is_a_missing_dependency(
    scenario: CommandScenario, key: str
) -> None:
    scenario.given_read_model(BookLoans, key, BookLoans(title="Dune", on_loan=False))

    result = await scenario.execute(BorrowTextKeyedBook(book_id=key))

    assert [r.reason for r in result.validation_results] == ["dependencyUnavailable"]
    scenario.should_not_have_appended()


def spy_on_read_models(stores: FakeEventStores) -> list[tuple[type, str]]:
    reads: list[tuple[type, str]] = []
    read_models = stores.store().read_models
    original = read_models.get_instance_by_key

    async def spy(read_model: type, key: str, **kwargs: Any) -> Any:
        reads.append((read_model, key))
        return await original(read_model, key, **kwargs)

    read_models.get_instance_by_key = spy  # type: ignore[method-assign]
    return reads


async def test_a_query_performed_from_a_command_handler_does_not_get_the_commands_read_model(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    book_id = book()
    scenario.given_read_model(BookLoans, book_id, BookLoans(title="Dune"))
    reads = spy_on_read_models(stores)

    result = await scenario.execute(PeekAtLoansWhileBorrowing(book_id=book_id))

    assert result.validation_results == []
    assert result.response.validation_results == []
    assert result.response.data == [LoanPeek(saw_loans=False)]
    assert reads == []


async def test_a_query_performed_from_a_command_handler_without_a_key_is_not_refused(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    reads = spy_on_read_models(stores)

    result = await scenario.execute(PeekAtLoansWhileBorrowing(book_id=None))

    assert result.validation_results == []
    assert result.response.validation_results == []
    assert result.response.data == [LoanPeek(saw_loans=False)]
    assert reads == []


async def test_a_query_performed_with_a_context_after_its_command_ended_does_not_get_the_commands_read_model(
    stores: FakeEventStores,
) -> None:
    book_id = book()
    stores.store().read_models.set(BookLoans, book_id, BookLoans(title="Dune"))
    arc = application(stores)
    context = arc.context()
    executed = await arc.execute(BorrowExistingBook(book_id=book_id), context)
    assert executed.is_success
    reads = spy_on_read_models(stores)

    peeked = await arc.perform(LoanPeek.peek, context)

    assert peeked.validation_results == []
    assert peeked.data == [LoanPeek(saw_loans=False)]
    assert reads == []


async def test_work_a_command_handler_started_does_not_get_the_commands_read_model(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    book_id = book()
    scenario.given_read_model(BookLoans, book_id, BookLoans(title="Dune"))
    reads = spy_on_read_models(stores)

    result = await scenario.execute(PeekAtLoansLater(book_id=book_id))
    result.response.gate.set()

    assert await result.response.task is False
    assert reads == []


async def test_an_observable_query_iterated_by_a_command_handler_does_not_get_the_commands_read_model(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    book_id = book()
    scenario.given_read_model(BookLoans, book_id, BookLoans(title="Dune"))
    reads = spy_on_read_models(stores)

    result = await scenario.execute(WatchLoansWhileBorrowing(book_id=book_id))

    assert result.validation_results == []
    assert result.response == LoanPeek(saw_loans=False)
    assert reads == []


async def test_a_command_still_gets_its_read_model_in_its_handler(
    scenario: CommandScenario, stores: FakeEventStores
) -> None:
    book_id = book()
    scenario.given_read_model(BookLoans, book_id, BookLoans(title="Dune"))
    reads = spy_on_read_models(stores)

    result = await scenario.execute(BorrowExistingBook(book_id=book_id))

    assert result.is_success
    assert reads == [(BookLoans, str(book_id))]


async def test_a_query_reads_the_event_log_of_its_tenant(stores: FakeEventStores) -> None:
    book_id = book()
    CommandScenario(application(stores), tenant_id="acme").given(book_id, BookAdded("Dune", "1"))
    arc = application(stores)

    in_tenant = await arc.perform(BookHistory.history_of, arc.context(tenant_id="acme"), book_id=str(book_id))
    elsewhere = await arc.perform(BookHistory.history_of, arc.context(), book_id=str(book_id))

    assert [h.event_type for h in in_tenant.data] == ["book-added"]
    assert elsewhere.data == []


async def test_a_command_fails_with_dependency_unavailable_when_chronicle_is_not_started() -> None:
    arc = Arc("Library", packages=["chronicle_library"]).use(Chronicle())

    result = await arc.execute(AddBook(id=book(), title="Dune", isbn="1"))

    assert [r.reason for r in result.validation_results] == ["dependencyUnavailable"]
