# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Registering an author."""

from cratis_arc_chronicle.testing import CommandScenario

from features.authors.author_id import AuthorId
from features.authors.registration.register_author import AuthorRegistered, RegisterAuthor


async def test_a_librarian_appends_that_the_author_registered(librarian: CommandScenario) -> None:
    author_id = AuthorId.new()

    result = await librarian.execute(RegisterAuthor(id=author_id, name="  Octavia Butler "))

    assert result.is_success, result.to_wire()
    librarian.should_have_appended(AuthorRegistered(name="Octavia Butler"), event_source_id=author_id)


async def test_a_member_is_not_authorized(member: CommandScenario) -> None:
    result = await member.execute(RegisterAuthor(id=AuthorId.new(), name="Octavia Butler"))

    assert not result.is_authorized
    member.should_not_have_appended()


async def test_a_name_another_author_holds_violates_the_constraint(librarian: CommandScenario) -> None:
    await librarian.execute(RegisterAuthor(id=AuthorId.new(), name="Octavia Butler"))

    await librarian.execute(RegisterAuthor(id=AuthorId.new(), name="octavia butler"))

    librarian.should_have_constraint_violation("unique-author-name")
    librarian.should_not_have_appended()
