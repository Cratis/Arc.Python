# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Registering an author: the command, the event it appends and the constraint that keeps names unique."""

from __future__ import annotations

from dataclasses import dataclass

from cratis_arc import command, roles
from cratis_chronicle import ConstraintBuilder, constraint, event_type
from pydantic import BaseModel, Field

from ..author_id import AuthorId


@event_type
@dataclass
class AuthorRegistered:
    """An author joined the library."""

    name: str


@command
@roles("Librarian")
class RegisterAuthor(BaseModel):
    """Register an author. Only a librarian may."""

    id: AuthorId
    name: str = Field(min_length=1, max_length=100, description="The name of the author.")

    def handle(self) -> AuthorRegistered:
        return AuthorRegistered(name=self.name.strip())


@constraint
class UniqueAuthorName:
    """Two authors cannot share a name. Chronicle enforces it when the event is appended."""

    def define(self, builder: ConstraintBuilder) -> None:
        builder.unique("unique-author-name").on(AuthorRegistered, "name").ignore_casing()
