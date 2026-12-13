# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Simulations: a command that starts a branch through Arc's branches."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from cratis_arc import command
from cratis_arc_chronicle import Branches
from cratis_chronicle.branches import BranchLease
from pydantic import BaseModel

STARTED: list[Any] = []
"""Every branch :class:`StartSimulation` started."""

LEASE = BranchLease(duration=timedelta(hours=1), grace_period=timedelta(hours=1))


@command
class StartSimulation(BaseModel):
    simulation_id: str

    async def handle(self, branches: Branches) -> None:
        STARTED.append(await branches.start("Simulation", self.simulation_id, LEASE, tags=["pricing"]))
