# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing tasks: a read model with snapshot and observable queries."""

from __future__ import annotations

from cratis_arc import Observable, query, read_model
from pydantic import BaseModel

from ..task_id import TaskId
from ..task_title import TaskTitle
from ..tasks import Tasks


@read_model
class TaskItem(BaseModel):
    """A registered task."""

    id: TaskId
    title: TaskTitle

    @query
    def all_tasks(tasks: Tasks) -> list[TaskItem]:
        """Every task. Arc pages and sorts the list from the client's page, pageSize, sortBy and sortDirection."""
        return tasks.all()

    @query
    def task_by_id(id: TaskId, tasks: Tasks) -> TaskItem | None:
        """One task, by a concept argument."""
        return tasks.by_id(id)

    @query
    def observe_all_tasks(tasks: Tasks) -> Observable[list[TaskItem]]:
        """Every task, pushed again each time one is registered."""
        return tasks.changes
