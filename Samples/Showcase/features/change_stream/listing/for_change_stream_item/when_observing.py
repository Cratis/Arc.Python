# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observing the change stream items."""

from cratis_arc.testing import Scenario

from features.change_stream.adding.add_change_stream_item import AddChangeStreamItem
from features.change_stream.listing.change_stream_item import ChangeStreamItem


async def test_arc_pages_the_snapshot(scenario: Scenario) -> None:
    for id in range(1, 4):  # noqa: A001
        await scenario.execute(AddChangeStreamItem(id=id, label=f"Item {id}", value=id))

    result = await scenario.perform(ChangeStreamItem.all, page=1, page_size=2)

    assert [item.id for item in result.data] == [3]
    assert result.paging.total_items == 3
