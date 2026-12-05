# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: authors as a read model in MongoDB, with commands and (observable) queries over it."""

from __future__ import annotations

import datetime as dt
import enum
import uuid
from dataclasses import dataclass

from cratis_arc import Observable, ValidationResult, command, concept, query, read_model
from pydantic import BaseModel, Field

from cratis_arc_mongodb import Collection


@concept
@dataclass(frozen=True)
class AuthorId:
    value: uuid.UUID


class Genre(enum.Enum):
    FICTION = "fiction"
    POETRY = "poetry"


class Address(BaseModel):
    street_name: str


@read_model
class Author(BaseModel):
    """An author."""

    id: AuthorId
    first_name: str
    born: dt.date | None = None
    genre: Genre = Genre.FICTION
    tags: list[str] = Field(default_factory=list)
    address: Address | None = None

    @query
    async def all_authors(authors: Collection[Author]) -> list[Author]:
        """All authors, paged and sorted in MongoDB."""
        return authors.query(sort="first_name")  # type: ignore[return-value]

    @query
    async def by_genre(genre: Genre, authors: Collection[Author]) -> list[Author]:
        return await authors.find({"genre": genre}, sort="first_name")

    @query
    async def observe_authors(authors: Collection[Author]) -> Observable[list[Author]]:
        return await authors.observe(sort="first_name")


@command
class RegisterAuthor(BaseModel):
    first_name: str
    genre: Genre = Genre.FICTION

    async def handle(self, authors: Collection[Author]) -> AuthorId | ValidationResult:
        if await authors.count({"first_name": self.first_name}):
            return ValidationResult.error("The author is already registered", ["firstName"])
        author_id = AuthorId(uuid.uuid4())
        await authors.insert(Author(id=author_id, first_name=self.first_name, genre=self.genre))
        return author_id
