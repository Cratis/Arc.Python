# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The loan of a book: its events, and its state, which a Chronicle reducer folds per book."""

from __future__ import annotations

from dataclasses import dataclass

from cratis_chronicle import event_type, reducer

from ..registration.add_book import BookAdded


@event_type
@dataclass
class BookBorrowed:
    """A member borrowed a book."""

    borrower: str


@event_type
@dataclass
class BookReturned:
    """A borrowed book came back."""


@dataclass
class BookLoan:
    """Whether a book can be lent: what the borrowing commands decide on. A reducer folds it per book."""

    title: str = ""
    on_loan: bool = False
    borrower: str = ""


@reducer(BookLoan)
class BookLoanReducer:
    """Folds the book events into the loan state of each book."""

    def added(self, event: BookAdded, current: BookLoan | None) -> BookLoan:
        return BookLoan(title=event.title)

    def borrowed(self, event: BookBorrowed, current: BookLoan | None) -> BookLoan | None:
        return BookLoan(title=current.title, on_loan=True, borrower=event.borrower) if current else None

    def returned(self, event: BookReturned, current: BookLoan | None) -> BookLoan | None:
        return BookLoan(title=current.title) if current else None
