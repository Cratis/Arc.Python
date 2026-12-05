# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Removing an item from the observable collection."""

from cratis_arc.testing import Scenario

from features.observable_collection.adding.add_observable_collection_item import AddObservableCollectionItem
from features.observable_collection.listing.observable_collection_item import ObservableCollectionItem
from features.observable_collection.removing.remove_observable_collection_item import RemoveObservableCollectionItem


async def test_the_item_leaves_the_collection(scenario: Scenario) -> None:
    await scenario.execute(AddObservableCollectionItem(id=1, label="One"))
    await scenario.execute(AddObservableCollectionItem(id=2, label="Two"))

    await scenario.execute(RemoveObservableCollectionItem(id=1))

    result = await scenario.perform(ObservableCollectionItem.all)
    assert [item.id for item in result.data] == [2]
