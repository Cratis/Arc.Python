"""Fixture: authors registration."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from cratis_arc import ValidationResult, command, concept, roles


@concept
@dataclass(frozen=True)
class AuthorId:
    value: UUID


REGISTERED: list[str] = []


@command
class RegisterAuthor(BaseModel):
    """Registers a new author."""

    name: str = Field(min_length=2, max_length=50)

    def validate(self) -> list[ValidationResult]:
        if self.name == "Taken":
            return [ValidationResult.error("The name is taken", ["name"])]
        return []

    def handle(self) -> AuthorId:
        REGISTERED.append(self.name)
        return AuthorId(uuid4())


@command
@roles("Admin")
class RemoveAuthor(BaseModel):
    id: AuthorId

    def handle(self) -> None:
        return None
