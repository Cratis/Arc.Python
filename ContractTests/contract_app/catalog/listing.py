# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The product read model and its queries: one, many, with parameters, observable, scalar."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field

from cratis_arc import Observable, ObservableSubject, query, read_model, roles

from .concepts import Category, ProductId, Sku

PRODUCTS: list[Product] = []
SUBJECT: ObservableSubject[list[Product]] = ObservableSubject([])


@read_model
class Product(BaseModel):
    """A product in the catalog."""

    id: ProductId
    sku: Sku
    name: str
    category: Category
    tags: list[str] = []
    rating: float | None = None

    @query
    def all_products() -> list[Product]:
        """Every product."""
        return list(PRODUCTS)

    @query(http_method="GET")
    def by_id(id: ProductId) -> Product | None:
        """One product by its identifier."""
        return next((p for p in PRODUCTS if p.id == id), None)

    @query
    def search(
        term: Annotated[str, Field(min_length=2, max_length=40)],
        category: Category | None = None,
        limit: Annotated[int, Field(gt=0, le=100)] = 20,
    ) -> list[Product]:
        """Products whose name contains the term."""
        return [p for p in PRODUCTS if term.lower() in p.name.lower()][:limit]

    @query
    def observe_all() -> Observable[list[Product]]:
        """Every product, pushed on each change."""
        return SUBJECT

    @query
    def observe_by_category(category: Category) -> Observable[list[Product]]:
        return SUBJECT

    @query
    @roles("Admin")
    def count() -> int:
        """How many products there are."""
        return len(PRODUCTS)

    @query
    def names() -> list[str]:
        return [p.name for p in PRODUCTS]
