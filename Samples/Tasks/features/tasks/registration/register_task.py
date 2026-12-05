# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Registering a task: a model-bound command and its validator."""

from __future__ import annotations

from cratis_arc import ValidationResult, command, validator
from pydantic import BaseModel

from ..task_id import TaskId
from ..task_title import TaskTitle
from ..tasks import Tasks

MAX_TITLE_LENGTH = 100


@command
class RegisterTask(BaseModel):
    """Register a task."""

    id: TaskId
    title: TaskTitle

    def handle(self, tasks: Tasks) -> TaskId:
        tasks.register(self.id, self.title)
        return self.id


@validator(RegisterTask)
def validate_title(command: RegisterTask) -> list[ValidationResult]:
    """A title is required, is at most 100 characters, and does not begin with an exclamation mark."""
    title = command.title.value
    if not title.strip():
        return [ValidationResult.error("A title is required", ["title"])]
    results = []
    if len(title) > MAX_TITLE_LENGTH:
        results.append(ValidationResult.error("A title can have at most 100 characters", ["title"]))
    if title.startswith("!"):
        results.append(ValidationResult.error("A title cannot begin with an exclamation mark", ["title"]))
    return results
