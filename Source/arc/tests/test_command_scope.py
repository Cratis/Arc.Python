# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

import asyncio
from typing import Any

from cratis_arc import Arc, ArcContext
from cratis_arc.context import current_command_context
from cratis_arc.rehearsals import PRODUCTION
from cratis_arc.rehearsals.resolution import detached_context
from cratis_arc.services import Services, invoke


class Marker:
    pass


class Seen:
    """What resolving ``Marker`` saw, and work it started while it was resolved."""

    def __init__(self) -> None:
        self.while_resolving: Any = None
        self.in_body: Any = "not called"
        self.gate = asyncio.Event()
        self.started: asyncio.Task[Any] | None = None
        self.detached: Any = "not run"


def application(seen: Seen) -> Arc:
    arc = Arc("Scopes")

    async def later() -> Any:
        await seen.gate.wait()
        return current_command_context()

    def resolver(annotation: Any, context: ArcContext) -> Any:
        if annotation is not Marker:
            return Services.NOT_RESOLVED
        seen.while_resolving = current_command_context()
        seen.started = asyncio.ensure_future(later())
        seen.detached = detached_context(PRODUCTION).run(current_command_context)
        return Marker()

    arc.services.add_resolver(resolver)
    return arc


async def test_a_command_is_seen_only_while_its_function_parameters_are_resolved() -> None:
    seen = Seen()
    arc = application(seen)
    command = object()

    def handle(marker: Marker) -> None:
        seen.in_body = current_command_context()

    await invoke(handle, arc.context(), command=command)
    seen.gate.set()
    assert seen.started is not None
    in_started_work = await seen.started

    assert seen.while_resolving is command
    assert seen.in_body is None
    assert in_started_work is None
    assert seen.detached is None
    assert current_command_context() is None


async def test_no_command_is_seen_when_a_function_is_invoked_without_one() -> None:
    seen = Seen()
    arc = application(seen)

    def query(marker: Marker) -> None:
        return None

    await invoke(query, arc.context())
    seen.gate.set()
    assert seen.started is not None
    await seen.started

    assert seen.while_resolving is None
