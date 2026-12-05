# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Borrowing a book. A Plus feature: availability hides it from everyone else."""

from __future__ import annotations

from cratis_arc import Result, ValidationResult, command
from cratis_arc.availability import available
from pydantic import BaseModel, Field

from ..book_id import BookId
from .book_loan import BookBorrowed, BookLoan


@available(for_="Plus")
@command
class BorrowBook(BaseModel):
    """Borrow a book that is on the shelf."""

    book_id: BookId = Field(json_schema_extra={"key": True})
    borrower: str = Field(min_length=1, max_length=100)

    def handle(self, loan: BookLoan | None) -> Result[BookBorrowed, ValidationResult]:
        if loan is None:
            return Result.failure(ValidationResult.error("There is no such book", ["bookId"]))
        if loan.on_loan:
            return Result.failure(ValidationResult.error(f"{loan.title} is already on loan", ["bookId"]))
        return Result.success(BookBorrowed(borrower=self.borrower))
