"""Fixture: author listing."""

from __future__ import annotations

from cratis_arc import Observable, ObservableSubject, query, read_model
from pydantic import BaseModel

from .registration import REGISTERED

SUBJECT: ObservableSubject[list[Author]] = ObservableSubject()


@read_model
class Author(BaseModel):
    """An author."""

    name: str

    @query
    def all_authors() -> list[Author]:
        """All authors."""
        return [Author(name=n) for n in REGISTERED]

    @query
    def by_name(name: str, limit: int = 10) -> list[Author]:
        return [Author(name=n) for n in REGISTERED if n == name][:limit]

    @query
    def observe_all() -> Observable[list[Author]]:
        return SUBJECT
