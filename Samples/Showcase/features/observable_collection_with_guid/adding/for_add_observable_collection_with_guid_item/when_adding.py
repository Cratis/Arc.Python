# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding items to the observable collection."""

from uuid import UUID

from cratis_arc.testing import Scenario

from features.observable_collection_with_guid.adding.add_observable_collection_with_guid_item import (
    AddObservableCollectionWithGuidItem,
)
from features.observable_collection_with_guid.listing.observable_collection_with_guid_item import (
    ObservableCollectionWithGuidItem,
)

ONE = UUID("11111111-1111-1111-1111-111111111111")
TWO = UUID("22222222-2222-2222-2222-222222222222")


async def test_the_item_joins_the_collection(scenario: Scenario) -> None:
    await scenario.execute(AddObservableCollectionWithGuidItem(id=ONE, label="One"))

    result = await scenario.perform(ObservableCollectionWithGuidItem.all)

    assert [(item.id, item.label) for item in result.data] == [(ONE, "One")]


async def test_an_id_in_use_is_rejected(scenario: Scenario) -> None:
    await scenario.execute(AddObservableCollectionWithGuidItem(id=ONE, label="One"))

    result = await scenario.execute(AddObservableCollectionWithGuidItem(id=ONE, label="Again"))

    assert [error.message for error in result.validation_results] == [
        "There already is an item 11111111-1111-1111-1111-111111111111"
    ]
