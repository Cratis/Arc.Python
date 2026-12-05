# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observing the ticker."""

from collections.abc import Callable
from typing import Any

from cratis_arc.testing import Scenario

from features.ticker.observing.ticker import Ticker, TickerClock


async def test_the_counter_starts_at_zero(scenario: Scenario) -> None:
    result = await scenario.perform(Ticker.observe)

    assert result.data.count == 0


async def test_a_tick_reaches_the_subscribers(scenario: Scenario, service: Callable[[type], Any]) -> None:
    service(TickerClock).tick()

    result = await scenario.perform(Ticker.observe)

    assert result.data.count == 1
