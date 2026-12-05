# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Checks that an event model tells a whole story, so the board never shows an empty or a dangling slice.

A state change has a command and the events it appends, a view has a read model and the events it consumes, an
automation has the event it reacts to and the facts it records, every consumed event is produced by a slice, and a
fact is drawn before whatever uses it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .builder import Key, Slice

__all__ = ["check"]


def check(slices: list[Slice]) -> list[str]:
    """The problems of the slices (in reading order) as ``"Module/Feature/Slice: what is wrong"``."""
    positions = {s.key: i for i, s in enumerate(slices)}
    return [f"{s.label}: {problem}" for i, s in enumerate(slices) for problem in _problems(s, i, positions)]


def _problems(item: Slice, index: int, positions: dict[Key, int]) -> list[str]:
    problems: list[str] = []
    if item.type == 0:
        if not item.commands:
            problems.append("a state change without a command")
        if not item.events:
            problems.append("its command appends no events")
    elif item.type == 1:
        if item.model is None:
            problems.append("a view without a read model")
        if not item.events and not item.external:
            problems.append("a view that consumes no events (declare `consumes=` on the read model)")
        problems.extend(
            f"{e.name} is declared here but no command appends it" for e in item.events if e.owner == item.key
        )
        problems.extend(_consumed(item, index, positions))
    elif item.type == 2:
        if not item.external:
            problems.append("an automation that reacts to no event")
        if not item.events:
            problems.append("an automation that records no event")
        problems.extend(_consumed(item, index, positions))
    return problems


def _consumed(item: Slice, index: int, positions: dict[Key, int]) -> list[str]:
    problems: list[str] = []
    for event in item.external:
        if event.owner is None:
            problems.append(f"consumes {event.name}, which no slice produces")
        elif event.owner != item.key and positions.get(event.owner, -1) > index:
            producer = "/".join(p for p in event.owner if p)
            problems.append(f"consumes {event.name} before {producer} produces it")
    return problems
