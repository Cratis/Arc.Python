# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Registering a task whose title breaks a rule."""

import pytest
from cratis_arc.testing import Scenario

from features.tasks.listing.task_item import TaskItem
from features.tasks.registration.register_task import RegisterTask
from features.tasks.task_id import TaskId
from features.tasks.task_title import TaskTitle


@pytest.mark.parametrize(
    ("title", "message"),
    [
        ("  ", "A title is required"),
        ("x" * 101, "A title can have at most 100 characters"),
        ("!urgent", "A title cannot begin with an exclamation mark"),
    ],
)
async def test_it_is_rejected_and_nothing_is_stored(scenario: Scenario, title: str, message: str) -> None:
    result = await scenario.execute(RegisterTask(id=TaskId.new(), title=TaskTitle(title)))

    assert not result.is_valid
    assert [(r.message, list(r.members)) for r in result.validation_results] == [(message, ["title"])]
    assert (await scenario.perform(TaskItem.all_tasks)).data == []
