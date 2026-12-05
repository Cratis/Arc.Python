# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Performing the task queries: paging and sorting, a concept argument, and the observable snapshot."""

import pytest
from cratis_arc.testing import Scenario

from features.tasks.listing.task_item import TaskItem
from features.tasks.registration.register_task import RegisterTask
from features.tasks.task_id import TaskId
from features.tasks.task_title import TaskTitle


@pytest.fixture
async def registered(scenario: Scenario) -> list[TaskId]:
    ids = []
    for title in ["Charlie", "Alpha", "Delta", "Bravo"]:
        task_id = TaskId.new()
        await scenario.execute(RegisterTask(id=task_id, title=TaskTitle(title)))
        ids.append(task_id)
    return ids


async def test_all_tasks_is_sorted_and_paged(scenario: Scenario, registered: list[TaskId]) -> None:
    result = await scenario.perform(TaskItem.all_tasks, page=1, page_size=2, sort_by="title", sort_direction="desc")

    assert [item.title.value for item in result.data] == ["Bravo", "Alpha"]
    assert result.paging.total_items == 4


async def test_task_by_id_takes_a_concept_argument(scenario: Scenario, registered: list[TaskId]) -> None:
    result = await scenario.perform(TaskItem.task_by_id, id=registered[2])

    assert result.data.title == TaskTitle("Delta")


async def test_observe_all_tasks_starts_with_the_current_value(scenario: Scenario, registered: list[TaskId]) -> None:
    result = await scenario.perform(TaskItem.observe_all_tasks)

    assert [item.id for item in result.data] == registered
