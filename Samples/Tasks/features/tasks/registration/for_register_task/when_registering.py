# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Registering a task with a valid title."""

from cratis_arc.testing import Scenario

from features.tasks.listing.task_item import TaskItem
from features.tasks.registration.register_task import RegisterTask
from features.tasks.task_id import TaskId
from features.tasks.task_title import TaskTitle


async def test_it_succeeds_and_answers_the_id(scenario: Scenario) -> None:
    task_id = TaskId.new()

    result = await scenario.execute(RegisterTask(id=task_id, title=TaskTitle("Plan release")))

    assert result.is_success, result.to_wire()
    assert result.response == task_id


async def test_the_task_is_listed(scenario: Scenario) -> None:
    task_id = TaskId.new()
    await scenario.execute(RegisterTask(id=task_id, title=TaskTitle("Plan release")))

    listed = await scenario.perform(TaskItem.all_tasks)

    assert [(item.id, item.title.value) for item in listed.data] == [(task_id, "Plan release")]
