# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Removing change stream items."""

from cratis_arc.testing import Scenario

from features.change_stream.adding.add_change_stream_item import AddChangeStreamItem
from features.change_stream.listing.change_stream_item import ChangeStreamItem
from features.change_stream.removing.remove_change_stream_item import RemoveChangeStreamItem


async def test_the_item_is_removed(scenario: Scenario) -> None:
    await scenario.execute(AddChangeStreamItem(id=1, label="Alpha", value=10))

    await scenario.execute(RemoveChangeStreamItem(id=1))

    result = await scenario.perform(ChangeStreamItem.all)
    assert result.data == []
