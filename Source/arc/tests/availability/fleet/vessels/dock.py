# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from cratis_arc import command
from cratis_arc.availability import Condition, available
from pydantic import BaseModel


@available(for_="Plus")
@available(when=Condition.not_equal("arguments.vesselId", "blocked"))
@command
class DockVessel(BaseModel):
    """Docks a vessel."""

    vessel_id: str

    def handle(self) -> str:
        return f"docked {self.vessel_id}"
