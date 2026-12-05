# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Returning a borrowed book. A Plus feature, like borrowing."""

from __future__ import annotations

from cratis_arc import Result, ValidationResult, command
from cratis_arc.availability import available
from pydantic import BaseModel, Field

from ..book_id import BookId
from .book_loan import BookLoan, BookReturned


@available(for_="Plus")
@command
class ReturnBook(BaseModel):
    """Return a borrowed book."""

    book_id: BookId = Field(json_schema_extra={"key": True})

    def handle(self, loan: BookLoan | None) -> Result[BookReturned, ValidationResult]:
        if loan is None or not loan.on_loan:
            return Result.failure(ValidationResult.error("The book is not on loan", ["bookId"]))
        return Result.success(BookReturned())
