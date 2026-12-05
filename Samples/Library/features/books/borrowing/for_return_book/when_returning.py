# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Returning a borrowed book."""

from cratis_arc_chronicle.testing import CommandScenario

from features.books.book_id import BookId
from features.books.borrowing.book_loan import BookLoan, BookReturned
from features.books.borrowing.return_book import ReturnBook


async def test_a_book_on_loan_comes_back(plus_member: CommandScenario) -> None:
    book_id = BookId.new()
    plus_member.given_read_model(BookLoan, book_id, BookLoan(title="Kindred", on_loan=True, borrower="grace"))

    result = await plus_member.execute(ReturnBook(book_id=book_id))

    assert result.is_success, result.to_wire()
    plus_member.should_have_appended(BookReturned(), event_source_id=book_id)


async def test_a_book_on_the_shelf_cannot_be_returned(plus_member: CommandScenario) -> None:
    book_id = BookId.new()
    plus_member.given_read_model(BookLoan, book_id, BookLoan(title="Kindred"))

    result = await plus_member.execute(ReturnBook(book_id=book_id))

    assert [r.message for r in result.validation_results] == ["The book is not on loan"]
