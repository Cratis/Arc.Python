# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observable query results: streams of snapshots a client subscribes to.

An observable query returns an :class:`Observable`. Arc serves it as an HTTP snapshot, over Server-Sent Events,
over a WebSocket, or through the multiplexed hubs, re-sending the result each time the stream emits.

* :class:`ObservableSubject` holds a current value and pushes new ones (the ``BehaviorSubject`` of Arc on .NET).
* :func:`observe` turns an async generator into an observable.
* An async generator function declared as a query is observable too.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Generic, TypeVar

__all__ = ["NOT_READY", "Observable", "ObservableSubject", "observe"]

T = TypeVar("T")


class _NotReady:
    def __repr__(self) -> str:
        return "NOT_READY"

    def __bool__(self) -> bool:
        return False


NOT_READY: Any = _NotReady()
"""The current value of a stream that has not produced its first value."""


class Observable(Generic[T]):
    """A stream of values. Subclass it, or use :class:`ObservableSubject` or :func:`observe`.

    ``identity_key`` names the item key (snake_case or camelCase) that identifies the items of a collection when the
    hubs compute change sets; ``None`` uses ``id``.
    """

    identity_key: str | None = None

    def current(self) -> T:
        """The value an HTTP snapshot can serve now, or :data:`NOT_READY`."""
        return NOT_READY  # type: ignore[no-any-return]

    def subscribe(self) -> AsyncIterator[T]:
        """A new iterator of values, starting with the current value when there is one."""
        raise NotImplementedError

    async def close(self) -> None:
        """Release what the stream holds; called when the last subscriber leaves."""


class ObservableSubject(Observable[T]):
    """An observable that holds its latest value and pushes every new one to its subscribers.

    >>> subject = ObservableSubject([1, 2])
    >>> subject.next([1, 2, 3])
    """

    def __init__(self, initial: Any = NOT_READY, *, identity_key: str | None = None) -> None:
        self._value: Any = initial
        self.identity_key = identity_key
        self._queues: set[asyncio.Queue[Any]] = set()
        self._completed = False
        self._on_close: list[Callable[[], Awaitable[None] | None]] = []

    @property
    def value(self) -> T:
        return self._value  # type: ignore[no-any-return]

    def current(self) -> T:
        return self._value  # type: ignore[no-any-return]

    def next(self, value: T) -> None:
        """Emit a new value."""
        self._value = value
        for queue in list(self._queues):
            _offer_latest(queue, value)

    def complete(self) -> None:
        """End the stream for every subscriber."""
        self._completed = True
        for queue in list(self._queues):
            _offer_latest(queue, _COMPLETE)

    def on_close(self, callback: Callable[[], Awaitable[None] | None]) -> None:
        """Run ``callback`` when the subject is closed, to stop whatever feeds it."""
        self._on_close.append(callback)

    async def close(self) -> None:
        """Run the close callbacks once no subscriber remains; a host may call it after each subscriber leaves."""
        if self._queues:
            return
        for callback in self._on_close:
            result = callback()
            if asyncio.iscoroutine(result):
                await result
        self._on_close.clear()

    async def subscribe(self) -> AsyncIterator[T]:  # type: ignore[override]
        queue: asyncio.Queue[Any] = asyncio.Queue()
        self._queues.add(queue)
        try:
            if self._value is not NOT_READY:
                yield self._value
            if self._completed:
                return
            while True:
                item = await queue.get()
                if item is _COMPLETE:
                    return
                yield item
        finally:
            self._queues.discard(queue)
            if not self._queues:
                await self.close()


_COMPLETE = object()


def _offer_latest(queue: asyncio.Queue[Any], value: Any) -> None:
    # A slow subscriber only needs the latest snapshot; drop what it has not read yet.
    if value is not _COMPLETE:
        while not queue.empty():
            try:
                pending = queue.get_nowait()
            except asyncio.QueueEmpty:  # pragma: no cover
                break
            if pending is _COMPLETE:
                queue.put_nowait(pending)
                return
    queue.put_nowait(value)


class _GeneratorObservable(Observable[T]):
    def __init__(self, factory: Callable[[], AsyncIterator[T]], identity_key: str | None = None) -> None:
        self._factory = factory
        self.identity_key = identity_key

    def subscribe(self) -> AsyncIterator[T]:
        return self._factory()


def observe(
    factory: Callable[[], AsyncIterator[T]] | AsyncIterator[T], *, identity_key: str | None = None
) -> Observable[T]:
    """An observable over an async generator (or a function creating one per subscriber).

    >>> async def ticks():
    ...     yield 1
    >>> stream = observe(ticks)
    """
    if callable(factory) and not hasattr(factory, "__anext__"):
        return _GeneratorObservable(factory, identity_key)  # type: ignore[arg-type]
    iterator = factory
    return _GeneratorObservable(lambda: iterator, identity_key)  # type: ignore[arg-type,return-value]


def as_observable(value: Any) -> Observable[Any] | None:
    """The observable a query returned, or ``None`` when it returned a plain value."""
    if isinstance(value, Observable):
        return value
    if hasattr(value, "__anext__"):
        return observe(value)
    return None
