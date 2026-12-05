# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observing a counter the server ticks every second."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from cratis_arc import Observable, ObservableSubject, query, read_model
from pydantic import BaseModel

TICK_SECONDS = 1.0


@read_model
class Ticker(BaseModel):
    """The live counter: how often the server has ticked, and when it did so last."""

    count: int
    last_updated: datetime

    @query
    def observe(clock: TickerClock) -> Observable[Ticker]:
        """The counter, pushed to every subscriber each time the server ticks."""
        return clock.ticks


class TickerClock:
    """Ticks while the application runs. Registered as a singleton service and started by the host."""

    def __init__(self) -> None:
        self.ticks: ObservableSubject[Ticker] = ObservableSubject(Ticker(count=0, last_updated=datetime.now(UTC)))

    def tick(self) -> None:
        """Count one tick and tell every subscriber."""
        self.ticks.next(Ticker(count=self.ticks.value.count + 1, last_updated=datetime.now(UTC)))

    async def run(self) -> None:
        """Tick every second until cancelled."""
        while True:
            await asyncio.sleep(TICK_SECONDS)
            self.tick()
