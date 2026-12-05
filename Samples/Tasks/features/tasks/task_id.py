# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity of a task."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class TaskId:
    """Identifies a task. A concept: a GUID on the wire, its own type in Python."""

    value: UUID

    @staticmethod
    def new() -> TaskId:
        """A new, unique task identity."""
        return TaskId(uuid4())
