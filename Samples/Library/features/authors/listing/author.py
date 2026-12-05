# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Listing authors: the read model Chronicle projects from the author events, and its queries."""

from __future__ import annotations

from cratis_arc import Observable, query, read_model
from cratis_arc_mongodb import Collection, document
from cratis_chronicle import ProjectionBuilder, projection
from pydantic import BaseModel

from ..author_id import AuthorId
from ..registration.register_author import AuthorRegistered


@read_model
@document(collection="Author")
class Author(BaseModel):
    """An author of the library. Chronicle projects it into MongoDB; Arc reads it from there."""

    id: AuthorId
    name: str

    @query
    async def all_authors(authors: Collection[Author]) -> Observable[list[Author]]:
        """Every author, pushed again each time Chronicle projects a change."""
        return await authors.observe(sort="name")

    @query
    async def authors_page(authors: Collection[Author]) -> list[Author]:
        """Authors, paged and sorted in MongoDB from the client's page, pageSize, sortBy and sortDirection."""
        return authors.query(sort="name")  # type: ignore[return-value]


@projection(Author)
class AuthorProjection:
    """An author per AuthorRegistered event; the event source id is the author id."""

    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(AuthorRegistered).set("name", from_="name")
