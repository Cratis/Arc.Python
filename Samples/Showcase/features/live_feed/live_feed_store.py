# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Demonstration-only in-memory storage of the live feed, shared by the posting and viewing slices."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, TypeVar, cast

from cratis_arc import NOT_READY, Observable, ObservableSubject

if TYPE_CHECKING:
    from .viewing.live_feed import LiveFeed

T = TypeVar("T")
U = TypeVar("U")


class LiveFeedStore:
    """The messages of the feed, as an observable. Registered as a singleton service."""

    def __init__(self) -> None:
        self.messages: ObservableSubject[list[LiveFeed]] = ObservableSubject([])

    def post(self, message: LiveFeed) -> None:
        """Append a message and tell every subscriber."""
        self.messages.next([*self.messages.value, message])

    def by_author(self, author: str) -> Observable[list[LiveFeed]]:
        """The messages of ``author``, again each time any message is posted."""
        return _Mapped(self.messages, lambda messages: [message for message in messages if message.author == author])


class _Mapped(Observable[U]):
    """``source`` with ``transform`` applied to each value, keeping the HTTP snapshot of ``source``."""

    def __init__(self, source: Observable[T], transform: Callable[[T], U]) -> None:
        self._source = source
        self._transform = transform

    def current(self) -> U:
        value = self._source.current()
        if value is NOT_READY:
            return cast(U, NOT_READY)
        return self._transform(value)

    async def subscribe(self) -> AsyncIterator[U]:
        async for value in self._source.subscribe():
            yield self._transform(value)
