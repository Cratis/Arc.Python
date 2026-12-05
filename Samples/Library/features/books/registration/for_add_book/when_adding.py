# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding a book to an author's shelf."""

from cratis_arc_chronicle.testing import CommandScenario

from features.authors.author_id import AuthorId
from features.books.book_id import BookId
from features.books.registration.add_book import AddBook, BookAdded


async def test_it_appends_that_the_book_was_added_for_the_book(member: CommandScenario) -> None:
    author_id, book_id = AuthorId.new(), BookId.new()

    result = await member.execute(AddBook(book_id=book_id, author_id=author_id, title="Kindred"))

    assert result.is_success, result.to_wire()
    member.should_have_appended(BookAdded(author_id=author_id.value, title="Kindred"), event_source_id=book_id)


async def test_an_empty_title_is_rejected(member: CommandScenario) -> None:
    result = await member.execute(AddBook(book_id=BookId.new(), author_id=AuthorId.new(), title="   "))

    assert [(r.message, list(r.members)) for r in result.validation_results] == [("A title is required", ["title"])]
    member.should_not_have_appended()
