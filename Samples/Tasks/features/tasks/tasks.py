# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Demonstration-only in-memory storage, shared by the registration and listing slices."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cratis_arc import ObservableSubject

from .task_id import TaskId
from .task_title import TaskTitle

if TYPE_CHECKING:
    from .listing.task_item import TaskItem


class Tasks:
    """The registered tasks, and an observable of all of them. Registered as a singleton service."""

    def __init__(self) -> None:
        self._items: dict[TaskId, TaskItem] = {}
        self.changes: ObservableSubject[list[TaskItem]] = ObservableSubject([], identity_key="id")

    def register(self, id: TaskId, title: TaskTitle) -> None:
        """Add a task and tell every observer."""
        from .listing.task_item import TaskItem

        self._items[id] = TaskItem(id=id, title=title)
        self.changes.next(self.all())

    def all(self) -> list[TaskItem]:
        """Every task, in the order they were registered."""
        return list(self._items.values())

    def by_id(self, id: TaskId) -> TaskItem | None:
        """One task, or None."""
        return self._items.get(id)
