# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Registering and adjusting products: commands with validation, nested models and every scalar type."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import uuid4

from cratis_arc import command, roles
from pydantic import BaseModel, Field

from .concepts import Availability, Category, ProductId, Sku
from .listing import PRODUCTS, SUBJECT, Product


@dataclass
class Dimensions:
    """Physical dimensions, in centimetres."""

    width: float
    height: float
    tags: list[str] = field(default_factory=list)


class Price(BaseModel):
    amount: Decimal = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)


class Receipt(BaseModel):
    """What registering returns besides the identifier."""

    product_id: ProductId
    registered_at: dt.datetime


@command
class RegisterProduct(BaseModel):
    """Registers a product in the catalog."""

    sku: str = Field(pattern=r"^[A-Z]{3}-\d{4}$", description="The stock keeping unit.")
    name: str = Field(min_length=2, max_length=80)
    category: Category
    availability: Availability = Availability.IN_STOCK
    price: Price
    dimensions: Dimensions | None = None
    quantity: int = Field(gt=0, le=10_000)
    discount: float = Field(default=0.0, ge=0.0, lt=1.0)
    released: dt.date
    opens_at: dt.time
    warranty: dt.timedelta
    labels: list[str] = []
    attributes: dict[str, int] = {}
    nickname: str | None = None

    def handle(self) -> ProductId:
        product = Product(
            id=ProductId(uuid4()), sku=Sku(self.sku), name=self.name, category=self.category, tags=self.labels
        )
        PRODUCTS.append(product)
        SUBJECT.next(list(PRODUCTS))
        return product.id


@command
@roles("Admin", "Stock")
class AdjustStock(BaseModel):
    product_id: ProductId
    delta: int

    def handle(self) -> None:
        return None


@command(treat_warnings_as_errors=True)
class RegisterMany(BaseModel):
    """Registers several products and returns a receipt for each."""

    products: list[RegisterProduct]

    def handle(self) -> list[Receipt]:
        return []
