# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing orders."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field

from cratis_arc import Observable, ObservableSubject, query, read_model

from .placing import OrderId

SUBJECT: ObservableSubject[list[Order]] = ObservableSubject([])


@read_model
class Order(BaseModel):
    """An order."""

    id: OrderId
    customer: str

    @query
    def by_customer(customer: Annotated[str, Field(max_length=20)]) -> list[Order]:
        return []

    @query
    def observe_all() -> Observable[list[Order]]:
        return SUBJECT
