# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding change stream items."""

from cratis_arc.testing import Scenario

from features.change_stream.adding.add_change_stream_item import AddChangeStreamItem
from features.change_stream.listing.change_stream_item import ChangeStreamItem


async def test_the_item_is_added(scenario: Scenario) -> None:
    await scenario.execute(AddChangeStreamItem(id=1, label="Alpha", value=10))

    result = await scenario.perform(ChangeStreamItem.all)

    assert result.data == [ChangeStreamItem(id=1, label="Alpha", value=10)]


async def test_an_id_in_use_is_rejected(scenario: Scenario) -> None:
    await scenario.execute(AddChangeStreamItem(id=1, label="Alpha", value=10))

    result = await scenario.execute(AddChangeStreamItem(id=1, label="Beta", value=20))

    assert not result.is_valid
