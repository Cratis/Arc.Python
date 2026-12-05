# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The version of the showcase items, which the server moves on every three seconds."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import TypeVar, cast

from cratis_arc import NOT_READY, Observable, ObservableSubject

TICK_SECONDS = 3.0

T = TypeVar("T")
U = TypeVar("U")


class ShowcaseClock:
    """Counts the versions of the showcase items. Registered as a singleton service and started by the host."""

    def __init__(self) -> None:
        self.versions: ObservableSubject[int] = ObservableSubject(0)

    def tick(self) -> None:
        """Move on to the next version and tell every subscriber."""
        self.versions.next(self.versions.value + 1)

    def select(self, transform: Callable[[int], U]) -> Observable[U]:
        """What ``transform`` makes of each version, with an HTTP snapshot of the current one."""
        return _Mapped(self.versions, transform)

    async def run(self) -> None:
        """Tick every three seconds until cancelled."""
        while True:
            await asyncio.sleep(TICK_SECONDS)
            self.tick()


class _Mapped(Observable[U]):
    """``source`` with ``transform`` applied to each value, keeping the HTTP snapshot of ``source``."""

    def __init__(self, source: Observable[T], transform: Callable[[T], U]) -> None:
        self._source = source
        self._transform = transform

    def current(self) -> U:
        value = self._source.current()
        if value is NOT_READY:
            return cast(U, NOT_READY)
        return self._transform(value)

    async def subscribe(self) -> AsyncIterator[U]:
        async for value in self._source.subscribe():
            yield self._transform(value)
