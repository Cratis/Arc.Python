# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The four kinds of query: observable and regular, each returning one item or a collection."""

from __future__ import annotations

from datetime import UTC, datetime

from cratis_arc import Observable, query, read_model
from pydantic import BaseModel

from ..showcase_clock import ShowcaseClock

STATIC_ITEMS = 5


@read_model
class ShowcaseItem(BaseModel):
    """An item that demonstrates the four kinds of query."""

    id: int
    name: str
    updated_at: datetime

    @query
    def latest(clock: ShowcaseClock) -> Observable[ShowcaseItem]:
        """Observable, one item: the latest version of the showcase item."""
        return clock.select(_latest)

    @query
    def all(clock: ShowcaseClock) -> Observable[list[ShowcaseItem]]:
        """Observable, a collection: the items of the latest version. Arc pages and sorts every emission."""
        return clock.select(_items)

    @query
    def by_id(id: int) -> ShowcaseItem:  # noqa: A002
        """Regular, one item by identifier."""
        return ShowcaseItem(id=id, name=f"Item #{id}", updated_at=_now())

    @query
    def get_all() -> list[ShowcaseItem]:
        """Regular, a fixed collection."""
        return [ShowcaseItem(id=id, name=f"Static Item #{id}", updated_at=_now()) for id in range(1, STATIC_ITEMS + 1)]


def _now() -> datetime:
    return datetime.now(UTC)


def _latest(version: int) -> ShowcaseItem:
    return ShowcaseItem(id=max(version, 1), name=f"Update #{version}" if version else "Initial", updated_at=_now())


def _items(version: int) -> list[ShowcaseItem]:
    suffix = f" (v{version})" if version else ""
    names = ["Alpha", "Beta", "Gamma", *(["Delta"] if version else [])]
    return [ShowcaseItem(id=index, name=name + suffix, updated_at=_now()) for index, name in enumerate(names, 1)]
