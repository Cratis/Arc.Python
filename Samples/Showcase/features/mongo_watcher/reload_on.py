# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""A result loaded again whenever any of several observables emits: a live join of collections."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypeVar

from cratis_arc import Observable, observe

T = TypeVar("T")


def reload_on(load: Callable[[], Awaitable[T]], *sources: Observable[Any]) -> Observable[T]:
    """``load`` again each time one of ``sources`` emits (``Collection.observe()`` follows one collection only)."""

    async def stream() -> AsyncIterator[T]:
        changed = asyncio.Event()

        async def follow(source: Observable[Any]) -> None:
            async for _ in source.subscribe():
                changed.set()

        followers = [asyncio.create_task(follow(source)) for source in sources]
        try:
            while True:
                await changed.wait()
                changed.clear()
                yield await load()
        finally:
            for follower in followers:
                follower.cancel()

    return observe(stream, identity_key="id")
