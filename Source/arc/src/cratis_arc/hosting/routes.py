# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Extra routes integrations add to the Arc host (availability, event model, health...)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.websockets import WebSocket

__all__ = ["HttpRoute", "WebSocketRoute"]

HttpHandler = Callable[[Request, Any], Awaitable[Response | None]]
WebSocketHandler = Callable[[WebSocket, Any], Awaitable[None]]


@dataclass(frozen=True)
class HttpRoute:
    """An HTTP route. ``prefix=True`` matches the path and everything below it. Returning ``None`` passes on."""

    path: str
    methods: tuple[str, ...]
    handler: HttpHandler
    prefix: bool = False

    def matches(self, method: str, path: str) -> bool:
        if method.upper() not in self.methods:
            return False
        if self.prefix:
            return path == self.path or path.startswith(self.path.rstrip("/") + "/")
        return path.rstrip("/").lower() == self.path.rstrip("/").lower()


@dataclass(frozen=True)
class WebSocketRoute:
    path: str
    handler: WebSocketHandler

    def matches(self, path: str) -> bool:
        return path.rstrip("/").lower() == self.path.rstrip("/").lower()
