# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observing the collection, sorted by the client."""

from cratis_arc.testing import Scenario

from features.observable_collection.adding.add_observable_collection_item import AddObservableCollectionItem
from features.observable_collection.listing.observable_collection_item import ObservableCollectionItem


async def test_arc_sorts_the_snapshot(scenario: Scenario) -> None:
    for id, label in [(1, "Beta"), (2, "Alpha")]:  # noqa: A001
        await scenario.execute(AddObservableCollectionItem(id=id, label=label))

    result = await scenario.perform(ObservableCollectionItem.all, sort_by="label")

    assert [item.label for item in result.data] == ["Alpha", "Beta"]
