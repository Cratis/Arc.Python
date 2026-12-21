# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Books: events, a reducer, a projection, a reactor, a constraint, commands and a query."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from cratis_arc import ArcContext, Result, ValidationResult, command, concept, query, read_model
from cratis_arc.rehearsals import current_rehearsal
from cratis_arc.services import invoke
from cratis_arc_chronicle import ForEventSource, Schedule
from cratis_chronicle import (
    ConcurrencyScope,
    ConstraintBuilder,
    EventContext,
    EventSequence,
    ProjectionBuilder,
    constraint,
    event_type,
    projection,
    reactor,
    reducer,
)
from pydantic import BaseModel, Field


@concept
@dataclass(frozen=True)
class BookId:
    value: UUID


@event_type(id="book-added")
@dataclass
class BookAdded:
    title: str
    isbn: str


@event_type
@dataclass
class BookBorrowed:
    borrower: str


@event_type
@dataclass
class BookShelved:
    shelf: str


@event_type
@dataclass
class ShelfFilled:
    book: str


@event_type
@dataclass
class LoanEnded:
    book: str


@dataclass
class BookLoans:
    title: str = ""
    on_loan: bool = False


@dataclass
class Shelf:
    name: str = ""


@reducer(BookLoans)
class BookLoansReducer:
    def added(self, event: BookAdded, current: BookLoans | None) -> BookLoans:
        return BookLoans(title=event.title)

    def borrowed(self, event: BookBorrowed, current: BookLoans | None) -> BookLoans | None:
        return BookLoans(title=current.title, on_loan=True) if current else None


@projection(Shelf)
class ShelfProjection:
    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(BookShelved).set("name", from_="shelf")
        builder.removed_with(ShelfFilled)


@reactor
class LoanNotifications:
    def borrowed(self, event: BookBorrowed) -> None:
        return None


@dataclass
class CatalogOptions:
    source: str = "production"


HANDLED: list[tuple[str, str | None, str | None, str]] = []
"""What :class:`AddedBooks` handled: the catalog source, the rehearsal it ran in, the event's rehearsal and isbn."""


@reactor
class AddedBooks:
    """Created in the rehearsal of its event store, with that rehearsal's options."""

    def __init__(self, options: CatalogOptions = CatalogOptions()) -> None:  # noqa: B008
        self.options = options

    def added(self, event: BookAdded, context: EventContext) -> None:
        HANDLED.append((self.options.source, current_rehearsal().name, context.rehearsal, event.isbn))


@constraint
class UniqueIsbn:
    def define(self, builder: ConstraintBuilder) -> None:
        builder.unique("unique-isbn").on(BookAdded, "isbn")


@command
class AddBook(BaseModel):
    """The id field is a concept, so it is the event source id."""

    id: BookId
    title: str
    isbn: str

    def handle(self) -> BookAdded:
        return BookAdded(title=self.title, isbn=self.isbn)


@command
class RegisterBook(BaseModel):
    """No key: the id the handler returns is the event source id, and the response."""

    title: str

    def handle(self) -> tuple[BookId, BookAdded]:
        return BookId(uuid4()), BookAdded(title=self.title, isbn="")


@command
class BorrowBook(BaseModel):
    book_id: BookId = Field(json_schema_extra={"key": True})
    borrower: str

    def handle(self, loans: BookLoans | None) -> Result[BookBorrowed, ValidationResult]:
        if loans is None:
            return Result.failure(ValidationResult.error("The book does not exist", ["book_id"]))
        if loans.on_loan:
            return Result.failure(ValidationResult.error("The book is on loan", ["book_id"]))
        return Result.success(BookBorrowed(borrower=self.borrower))


@command
class BorrowMaybeKeyedBook(BaseModel):
    """A key that may be missing: an optional read model must not stand in for a read that never happened."""

    book_id: BookId | None = Field(default=None, json_schema_extra={"key": True})

    def handle(self, loans: BookLoans | None) -> BookBorrowed:
        return BookBorrowed(borrower="someone")


@command
class BorrowTextKeyedBook(BaseModel):
    book_id: str = Field(json_schema_extra={"key": True})

    def handle(self, loans: BookLoans | None) -> BookBorrowed:
        return BookBorrowed(borrower="someone")


@read_model
class LoanPeek(BaseModel):
    """What a query saw of ``BookLoans``: a query never gets a command's read model."""

    saw_loans: bool

    @query
    async def peek(loans: BookLoans | None = None) -> list[LoanPeek]:
        return [LoanPeek(saw_loans=loans is not None)]

    @query
    async def watch(context: ArcContext) -> AsyncIterator[LoanPeek]:
        yield LoanPeek(saw_loans=await loans_seen_by(context))


async def loans_seen_by(context: ArcContext) -> bool:
    """Whether a function invoked with ``context`` gets ``BookLoans`` injected."""

    def look(loans: BookLoans | None = None) -> bool:
        return loans is not None

    return bool(await invoke(look, context))


@dataclass
class LaterPeek:
    """Work a command handler started: it looks for ``BookLoans`` once ``gate`` is set."""

    gate: asyncio.Event
    task: asyncio.Future[bool]


@command
class PeekAtLoansWhileBorrowing(BaseModel):
    """Performs a query with its own context from inside its handler and answers with what the query returned."""

    book_id: BookId | None = Field(default=None, json_schema_extra={"key": True})

    async def handle(self, context: ArcContext) -> Any:
        return await context.arc.perform(LoanPeek.peek, context)


@command
class PeekAtLoansLater(BaseModel):
    """Starts work that looks for ``BookLoans`` with the command's context after the command ended."""

    book_id: BookId = Field(json_schema_extra={"key": True})

    def handle(self, context: ArcContext) -> LaterPeek:
        gate = asyncio.Event()

        async def later() -> bool:
            await gate.wait()
            return await loans_seen_by(context)

        return LaterPeek(gate=gate, task=asyncio.ensure_future(later()))


@command
class WatchLoansWhileBorrowing(BaseModel):
    """Performs an observable query with its own context and answers with the first value it iterates."""

    book_id: BookId = Field(json_schema_extra={"key": True})

    async def handle(self, context: ArcContext) -> Any:
        execution = await context.arc.query_pipeline.perform(context.arc.query_for(LoanPeek.watch), {}, context)
        assert execution.observable is not None
        return await anext(aiter(execution.observable.subscribe()))


@command
class BorrowExistingBook(BaseModel):
    book_id: BookId = Field(json_schema_extra={"key": True})

    def handle(self, loans: BookLoans) -> BookBorrowed:
        return BookBorrowed(borrower="someone")


@command(event_source_id="book")
class ShelveBook(BaseModel):
    book: BookId
    shelf: str
    shelf_tail: int | None = None

    def handle(self) -> list[object]:
        scope = ConcurrencyScope(self.shelf_tail) if self.shelf_tail is not None else None
        return [
            BookShelved(shelf=self.shelf),
            BookShelved(shelf=self.shelf.upper()),
            ForEventSource(self.shelf, ShelfFilled(book=str(self.book)), concurrency_scope=scope),
        ]


@command
class Unkeyed(BaseModel):
    title: str

    def handle(self) -> BookAdded:
        return BookAdded(title=self.title, isbn="")


@read_model
class BookHistory(BaseModel):
    event_type: str

    @query
    async def history_of(book_id: str, event_log: EventSequence) -> list[BookHistory]:
        events = await event_log.get_for_event_source_id(book_id)
        return [BookHistory(event_type=e.context.event_type.id) for e in events]


@command
class LendBook(BaseModel):
    """Records a loan and schedules its end in the same append."""

    book_id: BookId = Field(json_schema_extra={"key": True})
    borrower: str
    due: datetime
    other_book: str | None = None

    def handle(self) -> list[object]:
        return [
            BookBorrowed(borrower=self.borrower),
            Schedule(f"loan:{self.book_id.value}", self.due, LoanEnded(book=str(self.book_id.value))),
        ]


@command
class RenewLoan(BaseModel):
    book_id: BookId
    borrower: str
    due: datetime
    end_tail: int
    borrow_tail: int

    def handle(self) -> list[object]:
        ended = LoanEnded(book=str(self.book_id.value))
        return [
            ForEventSource(self.book_id, ended, concurrency_scope=ConcurrencyScope(self.end_tail)),
            ForEventSource(
                self.book_id, BookBorrowed(borrower=self.borrower), concurrency_scope=ConcurrencyScope(self.borrow_tail)
            ),
            Schedule(f"loan:{self.book_id.value}", self.due, ended),
        ]


@command
class LendNothing(BaseModel):
    """Returns a schedule without an event to append with it."""

    book_id: BookId = Field(json_schema_extra={"key": True})
    due: datetime

    def handle(self) -> list[object]:
        return [Schedule("loan", self.due, LoanEnded(book="x"))]
