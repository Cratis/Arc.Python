# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: cancelling an order, returning a receipt beside the event."""

from uuid import UUID

from cratis_arc import command
from pydantic import BaseModel

from .. import ShopEvent


class OrderCancelled(ShopEvent):
    order_id: UUID


class CancellationReceipt(BaseModel):
    number: int


@command
class CancelOrder(BaseModel):
    order_id: UUID

    def handle(self) -> tuple[CancellationReceipt, list[OrderCancelled]]:
        return CancellationReceipt(number=1), [OrderCancelled(order_id=self.order_id)]
