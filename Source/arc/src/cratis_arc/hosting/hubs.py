# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The multiplexed observable query hubs: ``/.cratis/queries/ws`` and ``/.cratis/queries/sse``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.websockets import WebSocket

if TYPE_CHECKING:
    from ..application import Arc
    from .asgi import ArcHost


class Hubs:
    def __init__(self, arc: Arc, host: ArcHost) -> None:
        self.arc = arc
        self.host = host

    async def close(self) -> None:
        return None

    async def websocket(self, websocket: WebSocket) -> None:
        await websocket.close(code=1000)

    async def sse(self, request: Request, path: str, method: str) -> Response | None:
        _ = (request, path, method)
        return None

    def _unused(self) -> Any:  # pragma: no cover
        return None
