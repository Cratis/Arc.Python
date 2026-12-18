# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: queries scoped to the caller's identity."""

from __future__ import annotations

from typing import Annotated, Any

from cratis_arc import ArcContext, CallerIdentity, Observable, ObservableSubject, query, read_model
from pydantic import BaseModel


class State:
    """What the queries recorded; reset by each test."""

    runs: list[tuple[str, str]] = []
    policy_arguments: list[dict[str, Any]] = []
    stream: ObservableSubject[list[Note]] = ObservableSubject()


def reset() -> None:
    State.runs = []
    State.policy_arguments = []
    State.stream = ObservableSubject([])


def watching(context: ArcContext) -> bool:
    """A policy that records the arguments it is shown."""
    State.policy_arguments.append(dict(context.query.arguments) if context.query else {})
    return True


@read_model
class Note(BaseModel):
    """A note."""

    holder: str
    category: str

    @query(authorize=watching)
    def mine(category: str, owner: Annotated[str, CallerIdentity.ID]) -> list[Note]:
        State.runs.append((owner, category))
        return [Note(holder=owner, category=category)]

    @query
    def named(user_name: Annotated[str, CallerIdentity.USER_NAME]) -> list[Note]:
        State.runs.append((user_name, ""))
        return [Note(holder=user_name, category="")]

    @query(allow_anonymous=True)
    def open_mine(owner: Annotated[str, CallerIdentity.ID]) -> list[Note]:
        State.runs.append((owner, ""))
        return [Note(holder=owner, category="")]

    @query
    def observe_mine(owner: Annotated[str, CallerIdentity.ID], category: str = "none") -> Observable[list[Note]]:
        State.runs.append((owner, category))
        return State.stream

    @query(allow_anonymous=True)
    def open_plain(category: str = "none") -> list[Note]:
        State.runs.append(("", category))
        return []
