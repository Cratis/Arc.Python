# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Serving observable queries: HTTP snapshot, direct SSE, direct WebSocket and the multiplexed hubs."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.websockets import WebSocket, WebSocketDisconnect

from ..context import ArcContext
from ..descriptors import QueryDescriptor
from ..results import QueryResult
from ..wire import dumps
from .request import AuthenticationFailed, build_context

if TYPE_CHECKING:
    from ..application import Arc
    from .asgi import ArcHost

__all__ = ["ObservableHost"]


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes")


class ObservableHost:
    """Transports for observable queries. The multiplexed hubs live in :mod:`cratis_arc.hosting.hubs`."""

    def __init__(self, arc: Arc, host: ArcHost) -> None:
        self.arc = arc
        self.host = host
        from .hubs import Hubs

        self.hubs = Hubs(arc, host)

    async def close(self) -> None:
        await self.hubs.close()

    async def http(
        self,
        request: Request,
        descriptor: QueryDescriptor,
        context: ArcContext,
        arguments: dict[str, Any],
        reserved: dict[str, Any],
        extra: dict[str, str],
    ) -> Response:
        execution = await self.arc.query_pipeline.perform(descriptor, arguments, context)
        accept = request.headers.get("accept", "")
        if execution.observable is None:
            result = execution.result
            return self.host.json(context, request, result.status, result.to_wire(), **extra)

        if "text/event-stream" in accept and request.method.upper() == "GET":
            return self.direct_sse(context, execution)

        result = execution.result
        if not result.is_ready and _truthy(reserved.get("waitforfirstresult", "false")):
            try:
                timeout = float(reserved.get("waitforfirstresulttimeout") or self.arc.options.observable_wait_timeout_seconds)
            except ValueError:
                timeout = self.arc.options.observable_wait_timeout_seconds
            timeout = max(0.0, min(timeout, 300.0))
            iterator = execution.observable.subscribe()
            try:
                value = await asyncio.wait_for(iterator.__anext__(), timeout=timeout)
                result = execution.emission(value)
            except asyncio.TimeoutError:
                result = QueryResult(correlation_id=context.correlation_id, is_ready=False)
                result.exception_messages.append("Timed out waiting for the first result")
                await _aclose(iterator)
                return self.host.json(context, request, 408, result.to_wire(), **extra)
            except StopAsyncIteration:
                result = QueryResult(correlation_id=context.correlation_id, is_ready=False)
                result.exception_messages.append("The stream completed without producing a result")
                return self.host.json(context, request, 500, result.to_wire(), **extra)
            await _aclose(iterator)
        elif result.is_ready:
            await execution.observable.close()
        return self.host.json(context, request, result.status, result.to_wire(), **extra)

    def direct_sse(self, context: ArcContext, execution: Any) -> Response:
        async def stream() -> AsyncIterator[bytes]:
            iterator = execution.observable.subscribe()
            try:
                async for value in iterator:
                    yield b"data: " + dumps(execution.emission(value).to_wire()) + b"\n\n"
            finally:
                await _aclose(iterator)

        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            self.arc.options.correlation_header: str(context.correlation_id),
        }
        return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)

    async def direct_websocket(self, websocket: WebSocket, descriptor: QueryDescriptor) -> None:
        context = await build_context(self.arc, websocket)
        if isinstance(context, AuthenticationFailed):
            await websocket.close(code=1008)
            return
        from .request import query_context_from, split_query_string

        reserved, arguments = split_query_string(websocket.query_params)
        query_context, error = query_context_from(
            reserved.get("page"), reserved.get("pagesize"), reserved.get("sortby"), reserved.get("sortdirection")
        )
        context.query = query_context
        await websocket.accept()
        execution = await self.arc.query_pipeline.perform(descriptor, arguments, context)
        if execution.observable is None or error:
            await websocket.send_text(json.dumps({"type": "Data", "data": _wire(execution.result)}))
            await websocket.close()
            return

        async def pump() -> None:
            iterator = execution.observable.subscribe()
            try:
                async for value in iterator:
                    await websocket.send_text(
                        dumps({"type": "Data", "data": execution.emission(value).to_wire()}).decode()
                    )
            finally:
                await _aclose(iterator)

        task = asyncio.create_task(pump())
        try:
            while True:
                message = await websocket.receive_text()
                try:
                    parsed = json.loads(message)
                except ValueError:
                    continue
                if isinstance(parsed, dict) and parsed.get("type") == "Ping":
                    await websocket.send_text(json.dumps({"type": "Pong", "timestamp": int(time.time() * 1000)}))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            task.cancel()

    async def hub_websocket(self, websocket: WebSocket) -> None:
        await self.hubs.websocket(websocket)

    async def sse_hub(self, request: Request, path: str, method: str) -> Response | None:
        return await self.hubs.sse(request, path, method)


def _wire(result: QueryResult) -> dict[str, Any]:
    return result.to_wire()


async def _aclose(iterator: Any) -> None:
    close = getattr(iterator, "aclose", None)
    if close is not None:
        try:
            await close()
        except Exception:  # noqa: BLE001
            pass
