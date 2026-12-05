# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

from cratis_arc import Arc
from cratis_arc.services import Services


class Clock:
    pass


class Reporter:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock


def test_constructor_injection_resolves_postponed_annotations() -> None:
    services = Services()
    services.add_singleton(Clock, Clock())
    services.add_transient(Reporter)

    reporter = services.resolve(Reporter, Arc("Injection").context())

    assert isinstance(reporter.clock, Clock)
