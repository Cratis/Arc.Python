# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing the authors Chronicle projected into MongoDB."""

import pytest
from cratis_arc.testing import Scenario
from cratis_arc_mongodb import MongoDB

from features.authors.author_id import AuthorId
from features.authors.listing.author import Author

pytestmark = pytest.mark.mongodb


@pytest.fixture
async def authors(mongodb: MongoDB) -> None:
    collection = mongodb.collection(Author)
    for name in ["Ursula K. Le Guin", "Octavia Butler", "N. K. Jemisin"]:
        await collection.insert(Author(id=AuthorId.new(), name=name))


async def test_the_page_is_sorted_and_paged_in_mongodb(reader: Scenario, authors: None) -> None:
    result = await reader.perform(Author.authors_page, page=0, page_size=2, sort_by="name", sort_direction="desc")

    assert [author.name for author in result.data] == ["Ursula K. Le Guin", "Octavia Butler"]
    assert result.paging.total_items == 3


async def test_the_live_list_starts_with_every_author_by_name(reader: Scenario, authors: None) -> None:
    result = await reader.perform(Author.all_authors)

    assert [author.name for author in result.data] == ["N. K. Jemisin", "Octavia Butler", "Ursula K. Le Guin"]
