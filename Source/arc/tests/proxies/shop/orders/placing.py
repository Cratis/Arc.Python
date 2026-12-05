# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Placing orders."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from cratis_arc import command, concept, roles


@concept
@dataclass(frozen=True)
class OrderId:
    value: UUID


class Priority(enum.IntEnum):
    LOW = 0
    HIGH_PRIORITY = 1


class Line(BaseModel):
    product: str
    quantity: int


@command
@roles("Clerk")
class PlaceOrder(BaseModel):
    """Places an order."""

    customer: str = Field(min_length=2, max_length=20)
    priority: Priority
    lines: list[Line]
    note: str | None = None

    def handle(self) -> OrderId:
        return OrderId(uuid4())
