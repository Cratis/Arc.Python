# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: shipping an order."""

from uuid import UUID

from cratis_arc import Result, ValidationResult, command
from pydantic import BaseModel

from .. import ShopEvent


class OrderShipped(ShopEvent):
    order_id: UUID


@command
class ShipOrder(BaseModel):
    """Ships an order."""

    order_id: UUID

    async def handle(self) -> Result[OrderShipped, ValidationResult]:
        return Result.success(OrderShipped(order_id=self.order_id))
