# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: placing an order."""

from uuid import UUID

from cratis_arc import command
from pydantic import BaseModel, Field

from .. import ShopEvent


class OrderPlaced(ShopEvent):
    order_id: UUID
    item: str
    quantity: int


@command(id="place-order")
class PlaceOrder(BaseModel):
    """Places an order for an item."""

    order_id: UUID = Field(json_schema_extra={"key": True})
    item: str = Field(min_length=2)
    quantity: int = Field(ge=1)
    note: str | None = None

    def handle(self) -> OrderPlaced:
        return OrderPlaced(order_id=self.order_id, item=self.item, quantity=self.quantity)
