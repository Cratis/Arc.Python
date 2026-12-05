# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""A command that says nothing about who may run it: the namespace rule in main.py decides."""

from __future__ import annotations

from datetime import UTC, datetime

from cratis_arc import command
from pydantic import BaseModel, Field


@command
class RunSecuredCommand(BaseModel):
    """Run a command in the protected namespace."""

    message: str = Field(min_length=1)

    def handle(self) -> str:
        return f"Command authorized and executed at {datetime.now(UTC):%H:%M:%S} — {self.message}"
