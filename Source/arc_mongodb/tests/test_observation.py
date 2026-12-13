# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observable behavior with a stand-in for the change stream."""

from __future__ import annotations

import asyncio
from typing import Any

from cratis_arc_mongodb import ChangeStreamObservable
from cratis_arc_mongodb.observation import DatabaseWatcher, change_streams_missing
from pymongo.errors import OperationFailure


class FakeWatcher:
    def __init__(self) -> None:
        self.listeners: list[Any] = []

    async def add(self, collection: str, listener: Any) -> None:
        self.listeners.append(listener)

    def remove(self, collection: str, listener: Any) -> None:
        self.listeners.remove(listener)

    def change(self) -> None:
        for listener in list(self.listeners):
            listener()


async def test_reloads_on_change_emits_only_differences_and_stops_with_the_last_subscriber() -> None:
    watcher = FakeWatcher()
    values = [[1], [1], [1, 2]]

    async def load() -> list[int]:
        return values.pop(0)

    async def factory() -> list[tuple[Any, str]]:
        return [(watcher, "author")]

    observable: ChangeStreamObservable[list[int]] = ChangeStreamObservable(load, factory)
    assert not observable.started
    iterator = observable.subscribe()
    assert await asyncio.wait_for(anext(iterator), 1) == [1]
    watcher.change()  # reloads [1]: nothing new
    await asyncio.sleep(0.05)
    assert values == [[1, 2]]
    watcher.change()
    assert await asyncio.wait_for(anext(iterator), 1) == [1, 2]
    await iterator.aclose()
    assert not observable.started and watcher.listeners == []


def test_recognizes_missing_change_streams() -> None:
    assert change_streams_missing(OperationFailure("The $changeStream stage is only supported on replica sets", 40573))
    assert not change_streams_missing(OperationFailure("node is recovering", 11600))


async def test_watcher_without_change_streams_polls_when_configured() -> None:
    class Database:
        name = "library"

        async def watch(self, *args: Any, **kwargs: Any) -> Any:
            raise OperationFailure("The $changeStream stage is only supported on replica sets", 40573)

    told = asyncio.Event()
    watcher = DatabaseWatcher(Database(), poll_interval=0.01)  # type: ignore[arg-type]
    await watcher.add("author", told.set)
    await asyncio.wait_for(told.wait(), 1)
    assert watcher.polling
    await watcher.close()
