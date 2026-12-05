# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Borrowing a book: a Plus feature."""

from cratis_arc_chronicle.testing import CommandScenario

from features.books.book_id import BookId
from features.books.borrowing.book_loan import BookBorrowed, BookLoan
from features.books.borrowing.borrow_book import BorrowBook


async def test_a_plus_member_borrows_a_book_on_the_shelf(plus_member: CommandScenario) -> None:
    book_id = BookId.new()
    plus_member.given_read_model(BookLoan, book_id, BookLoan(title="Kindred"))

    result = await plus_member.execute(BorrowBook(book_id=book_id, borrower="grace"))

    assert result.is_success, result.to_wire()
    plus_member.should_have_appended(BookBorrowed(borrower="grace"), event_source_id=book_id)


async def test_a_book_on_loan_cannot_be_borrowed(plus_member: CommandScenario) -> None:
    book_id = BookId.new()
    plus_member.given_read_model(BookLoan, book_id, BookLoan(title="Kindred", on_loan=True, borrower="ada"))

    result = await plus_member.execute(BorrowBook(book_id=book_id, borrower="grace"))

    assert [r.message for r in result.validation_results] == ["Kindred is already on loan"]
    plus_member.should_not_have_appended()


async def test_it_is_not_available_without_plus(member: CommandScenario) -> None:
    book_id = BookId.new()
    member.given_read_model(BookLoan, book_id, BookLoan(title="Kindred"))

    result = await member.execute(BorrowBook(book_id=book_id, borrower="bob"))

    assert (result.is_authorized, result.authorization_failure_reason) == (False, "NotAvailable")
    member.should_not_have_appended()
