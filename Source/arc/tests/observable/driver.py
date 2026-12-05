# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""A minimal in-loop ASGI client for long-lived responses: SSE streams and WebSockets.

Starlette's ``TestClient`` buffers a whole HTTP response and runs the app in another thread; these drive the app
on the test's own event loop so a test can read frames as they arrive and emit values in between.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import urlencode

TIMEOUT = 2.0


def _headers(headers: dict[str, str] | None) -> list[tuple[bytes, bytes]]:
    merged = {"host": "testserver", **(headers or {})}
    return [(k.lower().encode(), v.encode()) for k, v in merged.items()]


class SseStream:
    """A GET whose response body is read frame by frame."""

    def __init__(self, app: Any, path: str, headers: dict[str, str] | None = None, query: dict[str, str] | None = None):
        self.app = app
        self.scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": urlencode(query or {}).encode(),
            "root_path": "",
            "headers": _headers({"accept": "text/event-stream", **(headers or {})}),
            "client": ("127.0.0.1", 50000),
            "server": ("testserver", 80),
        }
        self.status: int | None = None
        self.response_headers: dict[str, str] = {}
        self.raw = b""
        self.ended = False
        self._frames: asyncio.Queue[Any] = asyncio.Queue()
        self._buffer = b""
        self._requested = False
        self._disconnect = asyncio.Event()
        self._started = asyncio.Event()
        self.task: asyncio.Task[None] | None = None

    async def _receive(self) -> dict[str, Any]:
        if not self._requested:
            self._requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await self._disconnect.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            self.status = message["status"]
            self.response_headers = {k.decode().lower(): v.decode() for k, v in message.get("headers", [])}
            self._started.set()
            return
        body = message.get("body", b"")
        self.raw += body
        self._buffer += body
        while b"\n\n" in self._buffer:
            frame, self._buffer = self._buffer.split(b"\n\n", 1)
            self._frames.put_nowait(json.loads(frame.decode().removeprefix("data: ")))
        if not message.get("more_body", False):
            self.ended = True
            self._frames.put_nowait(None)

    async def open(self) -> SseStream:
        self.task = asyncio.ensure_future(self.app(self.scope, self._receive, self._send))
        await asyncio.wait_for(self._started.wait(), TIMEOUT)
        return self

    async def next(self, timeout: float = TIMEOUT) -> Any:
        """The next ``data:`` frame, parsed; ``None`` when the response ended."""
        return await asyncio.wait_for(self._frames.get(), timeout)

    async def nothing_within(self, seconds: float = 0.1) -> bool:
        try:
            await asyncio.wait_for(self._frames.get(), seconds)
        except TimeoutError:
            return True
        return False

    async def close(self) -> None:
        """The client leaves."""
        self._disconnect.set()
        if self.task is not None:
            await asyncio.wait_for(self.task, TIMEOUT)


class WebSocketSession:
    """A WebSocket connection to the app."""

    def __init__(self, app: Any, path: str, headers: dict[str, str] | None = None, query: dict[str, str] | None = None):
        self.app = app
        self.scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": path,
            "raw_path": path.encode(),
            "query_string": urlencode(query or {}).encode(),
            "root_path": "",
            "headers": _headers(headers),
            "client": ("127.0.0.1", 50001),
            "server": ("testserver", 80),
            "subprotocols": [],
        }
        self._inbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._outbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.accepted = False
        self.close_code: int | None = None
        self.task: asyncio.Task[None] | None = None

    async def _receive(self) -> dict[str, Any]:
        return await self._inbound.get()

    async def _send(self, message: dict[str, Any]) -> None:
        self._outbound.put_nowait(message)

    async def open(self) -> WebSocketSession:
        self._inbound.put_nowait({"type": "websocket.connect"})
        self.task = asyncio.ensure_future(self.app(self.scope, self._receive, self._send))
        first = await asyncio.wait_for(self._outbound.get(), TIMEOUT)
        if first["type"] == "websocket.accept":
            self.accepted = True
        else:
            self.close_code = first.get("code")
        return self

    async def send_json(self, message: Any) -> None:
        self._inbound.put_nowait({"type": "websocket.receive", "text": json.dumps(message)})

    async def send_text(self, text: str) -> None:
        self._inbound.put_nowait({"type": "websocket.receive", "text": text})

    async def receive(self, timeout: float = TIMEOUT) -> dict[str, Any] | None:
        """The next message the server sent, parsed; ``None`` when the server closed the socket."""
        message = await asyncio.wait_for(self._outbound.get(), timeout)
        if message["type"] == "websocket.close":
            self.close_code = message.get("code")
            return None
        return json.loads(message["text"])

    async def receive_type(self, kind: str, timeout: float = TIMEOUT) -> dict[str, Any]:
        """The next message of ``kind``, skipping keep-alive pings."""
        while True:
            message = await self.receive(timeout)
            assert message is not None, f"closed while waiting for {kind}"
            if message["type"] == kind:
                return message
            assert message["type"] == "Ping", message

    async def nothing_within(self, seconds: float = 0.1) -> bool:
        try:
            message = await asyncio.wait_for(self._outbound.get(), seconds)
        except TimeoutError:
            return True
        return message["type"] == "websocket.send" and json.loads(message["text"])["type"] == "Ping"

    async def close(self) -> None:
        self._inbound.put_nowait({"type": "websocket.disconnect", "code": 1000})
        if self.task is not None:
            await asyncio.wait_for(self.task, TIMEOUT)
