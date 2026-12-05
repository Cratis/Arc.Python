# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: observable queries over a book catalog."""

from __future__ import annotations

from collections.abc import AsyncIterator

from pydantic import BaseModel

from cratis_arc import NOT_READY, Observable, ObservableSubject, observe, query, read_model


class State:
    """What the queries serve; reset by each test."""

    books: ObservableSubject[list[Book]] = ObservableSubject()
    pending: ObservableSubject[list[Book]] = ObservableSubject()
    closed: list[str] = []


def reset() -> None:
    State.books = ObservableSubject([])
    State.pending = ObservableSubject(NOT_READY)
    State.closed = []


@read_model
class Book(BaseModel):
    """A book."""

    id: str
    title: str

    @query
    def all_books() -> Observable[list[Book]]:
        return State.books

    @query
    def pending_books() -> Observable[list[Book]]:
        return State.pending

    @query(roles=["Librarian"])
    def restricted_books() -> Observable[list[Book]]:
        return State.books

    @query
    def books_titled(title: str) -> Observable[list[Book]]:
        return State.books

    @query
    def book_list() -> list[Book]:
        return [Book(id="1", title="Snapshot")]

    @query
    def failing_books() -> Observable[list[Book]]:
        async def stream() -> AsyncIterator[list[Book]]:
            yield [Book(id="1", title="First")]
            raise RuntimeError("the source broke")

        return observe(stream)

    @query
    def empty_books() -> Observable[list[Book]]:
        async def stream() -> AsyncIterator[list[Book]]:
            if False:  # pragma: no cover
                yield []

        return observe(stream)

    @query
    def tracked_books() -> Observable[list[Book]]:
        subject: ObservableSubject[list[Book]] = ObservableSubject([Book(id="1", title="Tracked")])
        subject.on_close(lambda: State.closed.append("tracked"))
        return subject
