# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observable queries over MongoDB change streams.

MongoDB serves a limited number of open change streams well, so a stream per subscription would not scale. A
:class:`DatabaseWatcher` opens **one** database-level change stream per client and database, started by the first
observer and closed when the last one leaves, and tells the observers of each collection that it changed. A broken
stream is reopened with backoff from its resume token (afresh after repeated failures), and every observer is told
to run again, because changes may have gone by in between.

Observation says *that* a collection changed; each :class:`ChangeStreamObservable` re-runs its query and emits the
new result when it differs from the last one. Change streams need a replica set or a sharded cluster: a standalone
server fails with :class:`ChangeStreamsNotSupported`, unless ``poll_interval`` is configured, in which case the
watcher re-runs its observers on that interval and logs a warning.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, TypeVar, cast

from cratis_arc.observable import NOT_READY, ObservableSubject
from cratis_arc.wire import encode
from pymongo.errors import OperationFailure, PyMongoError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Generator

    from pymongo.asynchronous.database import AsyncDatabase

__all__ = ["ChangeStreamObservable", "ChangeStreamsNotSupported", "DatabaseWatcher"]

logger = logging.getLogger("cratis_arc_mongodb")

T = TypeVar("T")

_FIRST_BACKOFF = 0.5
_MAX_BACKOFF = 10.0
_ALL = "*"


class ChangeStreamsNotSupported(RuntimeError):  # noqa: N818 - the name Arc on .NET uses
    """MongoDB cannot provide the change streams observable queries need."""

    def __init__(self, cause: BaseException | None = None) -> None:
        super().__init__(
            "MongoDB observable queries require change streams. Use a MongoDB replica set or a compatible service "
            "that supports change streams (a single node started with --replSet is enough), or configure "
            "MongoDB(poll_interval=...) to poll instead."
        )
        self.__cause__ = cause


def change_streams_missing(error: OperationFailure) -> bool:
    """Whether a watch failure says the server has no change streams, as opposed to a transient failure."""
    message = str(error)
    if error.code == 40573:
        return True
    if "$changestream" not in message.lower():
        return False
    lowered = message.lower()
    return (
        error.code in (40324, 16436, 115)
        or "not supported" in lowered
        or "unrecognized pipeline stage" in lowered
        or "only supported on replica sets" in lowered
    )


Listener = Callable[[], None]


class DatabaseWatcher:
    """The change stream of one database, shared by every observer of it."""

    def __init__(
        self,
        database: AsyncDatabase[Any],
        *,
        poll_interval: float | None = None,
        on_idle: Callable[[DatabaseWatcher], None] | None = None,
    ) -> None:
        self.database = database
        self.poll_interval = poll_interval
        self._on_idle = on_idle
        self._listeners: dict[str, set[Listener]] = {}
        self._task: asyncio.Task[None] | None = None
        self._opened: asyncio.Future[None] | None = None
        self.polling = False

    @property
    def observers(self) -> int:
        """The number of registered observers."""
        return sum(len(listeners) for listeners in self._listeners.values())

    async def add(self, collection: str, listener: Listener) -> None:
        """Tell ``listener`` when ``collection`` changes. Returns once the stream is open.

        Raises :class:`ChangeStreamsNotSupported` when the server cannot watch and no ``poll_interval`` is set.
        """
        self._listeners.setdefault(collection, set()).add(listener)
        if self._task is None or self._task.done():
            self._opened = asyncio.get_running_loop().create_future()
            self._task = asyncio.create_task(self._run(), name=f"arc-mongodb-watch-{self.database.name}")
        assert self._opened is not None
        try:
            await asyncio.shield(self._opened)
        except BaseException:
            self.remove(collection, listener)
            raise

    def remove(self, collection: str, listener: Listener) -> None:
        """Stop telling ``listener``; closes the stream when no observer is left."""
        listeners = self._listeners.get(collection)
        if listeners is not None:
            listeners.discard(listener)
            if not listeners:
                del self._listeners[collection]
        if not self._listeners:
            self._stop()
            if self._on_idle is not None:
                self._on_idle(self)

    async def close(self) -> None:
        """Close the stream and forget every observer."""
        self._listeners.clear()
        task = self._task
        self._stop()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    def _stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    def _notify(self, collection: str) -> None:
        targets = (
            [listener for listeners in self._listeners.values() for listener in listeners]
            if collection == _ALL
            else list(self._listeners.get(collection, ()))
        )
        for listener in targets:
            listener()

    def _set_opened(self, error: BaseException | None = None) -> bool:
        opened = self._opened
        if opened is None or opened.done():
            return False
        if error is None:
            opened.set_result(None)
        else:
            opened.set_exception(error)
        return True

    async def _run(self) -> None:
        token: Any = None
        failures = 0
        pipeline = [{"$project": {"ns": 1, "operationType": 1}}]
        while True:
            try:
                async with await self.database.watch(pipeline, resume_after=token) as stream:
                    if not self._set_opened():
                        # Reopened: changes may have gone by in between.
                        self._notify(_ALL)
                    failures = 0
                    async for change in stream:
                        token = stream.resume_token
                        operation = change.get("operationType")
                        if operation in ("dropDatabase", "invalidate"):
                            self._notify(_ALL)
                            continue
                        collection = (change.get("ns") or {}).get("coll")
                        if collection:
                            self._notify(collection)
                # The stream ended (it was invalidated): start afresh.
                token = None
            except asyncio.CancelledError:
                raise
            except OperationFailure as error:
                if change_streams_missing(error):
                    await self._without_change_streams(error)
                    return
                failures += 1
                token = None if failures >= 3 else token
                self._failed(error, failures)
            except PyMongoError as error:
                failures += 1
                token = None if failures >= 3 else token
                self._failed(error, failures)
            if failures >= 3 and self._set_opened(
                ConnectionError(f"The change stream of '{self.database.name}' could not be opened")
            ):
                # It never opened: fail the observers waiting for it instead of retrying behind their backs.
                return
            if failures:
                await asyncio.sleep(min(_FIRST_BACKOFF * 2 ** (failures - 1), _MAX_BACKOFF))

    def _failed(self, error: BaseException, failures: int) -> None:
        logger.warning(
            "The MongoDB change stream of '%s' stopped (%s); reopening it (attempt %d).",
            self.database.name,
            error,
            failures,
        )

    async def _without_change_streams(self, error: OperationFailure) -> None:
        if self.poll_interval is None:
            self._set_opened(ChangeStreamsNotSupported(error))
            return
        logger.warning(
            "MongoDB has no change streams for '%s' (it is not a replica set); observable queries poll every %ss.",
            self.database.name,
            self.poll_interval,
        )
        self.polling = True
        self._set_opened()
        while True:
            await asyncio.sleep(self.poll_interval)
            self._notify(_ALL)


class ChangeStreamObservable(ObservableSubject[T]):
    """An observable query result that runs ``load`` again whenever one of the watched collections changes.

    It starts when awaited (``await authors.observe()``, so an HTTP snapshot has a value at once) or when its first
    subscriber arrives, and stops following the change stream when the last subscriber leaves.
    """

    def __init__(
        self,
        load: Callable[[], Awaitable[T]],
        watcher: Callable[[], Awaitable[list[tuple[DatabaseWatcher, str]]]],
    ) -> None:
        super().__init__()
        self._load = load
        self._watcher_factory = watcher
        self._watched: list[tuple[DatabaseWatcher, str]] = []
        self._changed = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._start_lock = asyncio.Lock()
        self._encoded: Any = NOT_READY

    @property
    def started(self) -> bool:
        """Whether the observable follows its change stream."""
        return self._task is not None

    async def start(self) -> ChangeStreamObservable[T]:
        """Open the change stream, load the first result and follow changes. Idempotent."""
        async with self._start_lock:
            if self._task is not None:
                return self
            # Listen before loading, so a change between the load and the stream opening is not missed.
            try:
                for watcher, collection in await self._watcher_factory():
                    await watcher.add(collection, self._changed.set)
                    self._watched.append((watcher, collection))
                self._emit(await self._load())
            except BaseException:
                self._unwatch()
                raise
            self._changed.clear()
            self._task = asyncio.create_task(self._follow(), name="arc-mongodb-observe")
        return self

    def __await__(self) -> Generator[Any, None, ChangeStreamObservable[T]]:
        return self.start().__await__()

    async def subscribe(self) -> AsyncIterator[T]:  # type: ignore[override]
        await self.start()
        inner = cast("AsyncGenerator[T, None]", super().subscribe())
        try:
            async for value in inner:
                yield value
        finally:
            await inner.aclose()

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._unwatch()
        await super().close()

    def _unwatch(self) -> None:
        watched, self._watched = self._watched, []
        for watcher, collection in watched:
            watcher.remove(collection, self._changed.set)

    def _emit(self, value: T) -> None:
        encoded = encode(value)
        if encoded == self._encoded:
            return
        self._encoded = encoded
        self.next(value)

    async def _follow(self) -> None:
        while True:
            await self._changed.wait()
            self._changed.clear()
            try:
                self._emit(await self._load())
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("An observed MongoDB query failed; it runs again on the next change")
