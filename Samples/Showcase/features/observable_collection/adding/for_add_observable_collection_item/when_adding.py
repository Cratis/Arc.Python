# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding items to the observable collection."""

from cratis_arc.testing import Scenario

from features.observable_collection.adding.add_observable_collection_item import AddObservableCollectionItem
from features.observable_collection.listing.observable_collection_item import ObservableCollectionItem


async def test_the_item_joins_the_collection(scenario: Scenario) -> None:
    await scenario.execute(AddObservableCollectionItem(id=1, label="One"))

    result = await scenario.perform(ObservableCollectionItem.all)

    assert [(item.id, item.label) for item in result.data] == [(1, "One")]


async def test_an_id_in_use_is_rejected(scenario: Scenario) -> None:
    await scenario.execute(AddObservableCollectionItem(id=1, label="One"))

    result = await scenario.execute(AddObservableCollectionItem(id=1, label="Again"))

    assert [error.message for error in result.validation_results] == ["There already is an item 1"]
