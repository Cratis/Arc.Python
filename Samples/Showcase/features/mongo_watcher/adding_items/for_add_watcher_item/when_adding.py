# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding watcher items, each tenant to its own database."""

import pytest
from cratis_arc.testing import Scenario

from features.mongo_watcher.adding_items.add_watcher_item import AddWatcherItem
from features.mongo_watcher.items.watcher_item import WatcherItem

pytestmark = pytest.mark.mongodb


async def test_the_item_is_stored_in_the_tenants_database(mongo_scenario: Scenario) -> None:
    acme = mongo_scenario.in_tenant("acme")

    await acme.execute(AddWatcherItem(name="Anvil"))

    in_acme = await acme.perform(WatcherItem.paged)
    in_globex = await mongo_scenario.in_tenant("globex").perform(WatcherItem.paged)
    assert [item.name for item in in_acme.data] == ["Anvil"]
    assert in_globex.data == []


async def test_a_name_too_long_is_rejected(mongo_scenario: Scenario) -> None:
    result = await mongo_scenario.execute(AddWatcherItem.model_construct(name="x" * 101))

    assert not result.is_valid
