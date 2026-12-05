# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Removing an item from the observable collection."""

from uuid import UUID

from cratis_arc.testing import Scenario

from features.observable_collection_with_guid.adding.add_observable_collection_with_guid_item import (
    AddObservableCollectionWithGuidItem,
)
from features.observable_collection_with_guid.listing.observable_collection_with_guid_item import (
    ObservableCollectionWithGuidItem,
)
from features.observable_collection_with_guid.removing.remove_observable_collection_with_guid_item import (
    RemoveObservableCollectionWithGuidItem,
)

ONE = UUID("11111111-1111-1111-1111-111111111111")
TWO = UUID("22222222-2222-2222-2222-222222222222")


async def test_the_item_leaves_the_collection(scenario: Scenario) -> None:
    await scenario.execute(AddObservableCollectionWithGuidItem(id=ONE, label="One"))
    await scenario.execute(AddObservableCollectionWithGuidItem(id=TWO, label="Two"))

    await scenario.execute(RemoveObservableCollectionWithGuidItem(id=ONE))

    result = await scenario.perform(ObservableCollectionWithGuidItem.all)
    assert [item.id for item in result.data] == [TWO]
