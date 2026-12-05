# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Performing the showcase queries."""

from collections.abc import Callable
from typing import Any

from cratis_arc.testing import Scenario

from features.query_showcase.querying.showcase_item import ShowcaseItem
from features.query_showcase.showcase_clock import ShowcaseClock


async def test_by_id_answers_the_item_asked_for(scenario: Scenario) -> None:
    result = await scenario.perform(ShowcaseItem.by_id, id=7)

    assert result.data.name == "Item #7"


async def test_get_all_is_paged_and_sorted_by_arc(scenario: Scenario) -> None:
    result = await scenario.perform(ShowcaseItem.get_all, page=0, page_size=2, sort_by="id", sort_direction="desc")

    assert [item.id for item in result.data] == [5, 4]
    assert result.paging.total_items == 5


async def test_all_follows_the_version_of_the_clock(scenario: Scenario, service: Callable[[type], Any]) -> None:
    service(ShowcaseClock).tick()

    result = await scenario.perform(ShowcaseItem.all)

    assert [item.name for item in result.data] == ["Alpha (v1)", "Beta (v1)", "Gamma (v1)", "Delta (v1)"]
