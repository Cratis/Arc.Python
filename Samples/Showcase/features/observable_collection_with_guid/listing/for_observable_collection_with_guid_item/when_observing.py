# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observing the collection, sorted by the client."""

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


async def test_arc_sorts_the_snapshot(scenario: Scenario) -> None:
    for id, label in [(ONE, "Beta"), (TWO, "Alpha")]:  # noqa: A001
        await scenario.execute(AddObservableCollectionWithGuidItem(id=id, label=label))

    result = await scenario.perform(ObservableCollectionWithGuidItem.all, sort_by="label")

    assert [item.label for item in result.data] == ["Alpha", "Beta"]
