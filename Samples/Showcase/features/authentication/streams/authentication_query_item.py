# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Anonymous and authenticated observable queries side by side, to see what each caller gets."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from cratis_arc import Observable, allow_anonymous, authorize, query, read_model
from pydantic import BaseModel

REFRESH_SECONDS = 2.0


@read_model
@authorize()
class AuthenticationQueryItem(BaseModel):
    """A message that says when it was produced. Its queries need an authenticated caller unless they say otherwise."""

    message: str

    @allow_anonymous
    @query
    def anonymous() -> Observable[AuthenticationQueryItem]:
        """The stream for sign-in and other pre-authentication screens: open to everyone."""
        return _Clock("Anonymous stream")

    @query
    def authenticated() -> Observable[AuthenticationQueryItem]:
        """The stream that needs an authenticated caller."""
        return _Clock("Authenticated stream")


class _Clock(Observable[AuthenticationQueryItem]):
    """A message saying the time, every two seconds: an observable of its own, with an HTTP snapshot."""

    def __init__(self, kind: str) -> None:
        self._kind = kind

    def current(self) -> AuthenticationQueryItem:
        return AuthenticationQueryItem(message=f"{self._kind} — {datetime.now(UTC):%H:%M:%S}")

    async def subscribe(self) -> AsyncIterator[AuthenticationQueryItem]:  # type: ignore[override]
        while True:
            yield self.current()
            await asyncio.sleep(REFRESH_SECONDS)
