# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: the orders read model."""

from __future__ import annotations

from uuid import UUID

from cratis_arc import Observable, query, read_model
from pydantic import BaseModel

from .placing import OrderPlaced
from .shipping import OrderShipped


@read_model(consumes=[OrderPlaced, OrderShipped])
class Order(BaseModel):
    """An order."""

    order_id: UUID
    item: str
    shipped: bool

    @query
    def all_orders() -> list[Order]:
        return []

    @query
    def by_item(item: str) -> Observable[list[Order]]:
        raise NotImplementedError
