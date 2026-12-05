# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The title of a task."""

from __future__ import annotations

from dataclasses import dataclass

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class TaskTitle:
    """What a task is about. A concept over a string."""

    value: str
