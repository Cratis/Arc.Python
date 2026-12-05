# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Updating change stream items."""

from cratis_arc.testing import Scenario

from features.change_stream.adding.add_change_stream_item import AddChangeStreamItem
from features.change_stream.listing.change_stream_item import ChangeStreamItem
from features.change_stream.updating.update_change_stream_item import UpdateChangeStreamItem


async def test_the_item_is_replaced(scenario: Scenario) -> None:
    await scenario.execute(AddChangeStreamItem(id=1, label="Alpha", value=10))

    await scenario.execute(UpdateChangeStreamItem(id=1, label="Alpha", value=11))

    result = await scenario.perform(ChangeStreamItem.all)
    assert result.data == [ChangeStreamItem(id=1, label="Alpha", value=11)]


async def test_an_unknown_item_is_rejected(scenario: Scenario) -> None:
    result = await scenario.execute(UpdateChangeStreamItem(id=9, label="Nine", value=9))

    assert [error.message for error in result.validation_results] == ["There is no item 9"]
