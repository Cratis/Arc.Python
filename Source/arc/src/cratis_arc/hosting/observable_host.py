# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Serving observable queries: HTTP snapshot, direct SSE, direct WebSocket and the multiplexed hubs.

* HTTP snapshot: 200 with the current value, 202 (not ready) when the stream has none yet. With
  ``waitForFirstResult=true`` the host waits up to ``waitForFirstResultTimeout`` seconds (bounded by 300) for the first
  value: 408 when the wait expires, 500 when the stream completes without a value.
* Direct SSE: a GET accepting ``text/event-stream`` streams every emission as ``data: <query result>\\n\\n``.
* Direct WebSocket: an upgrade on the query route sends ``{"type": "Data", "data": <query result>}`` per emission and
  answers ``{"type": "Ping", "timestamp": t}`` with ``{"type": "Pong", "timestamp": t}`` (Unix milliseconds).
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from ..context import ArcContext
from ..descriptors import QueryDescriptor
from ..pipeline import QueryExecution
from ..results import QueryResult, ValidationResult
from ..wire import dumps
from .hubs import MAX_WEBSOCKET_MESSAGE_BYTES, EventStream, Hubs, QueryPerformer, redacted_error
from .request import AuthenticationFailed, build_context, query_context_from, split_query_string

if TYPE_CHECKING:
    from ..application import Arc
    from .asgi import ArcHost

__all__ = ["ObservableHost"]

MAX_WAIT_SECONDS = 300.0


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes")


class ObservableHost:
    """Transports for observable queries. The multiplexed hubs live in :mod:`cratis_arc.hosting.hubs`."""

    def __init__(self, arc: Arc, host: ArcHost) -> None:
        self.arc = arc
        self.host = host
        self.hubs = Hubs(arc, host)

    async def close(self) -> None:
        """End every observable connection: the hubs, direct streams and direct sockets."""
        await self.hubs.close()

    def _performer(self, target: QueryDescriptor | QueryPerformer) -> QueryPerformer:
        return self.hubs.performer(target) if isinstance(target, QueryDescriptor) else target

    async def http(
        self,
        request: Request,
        descriptor: QueryDescriptor,
        context: ArcContext,
        arguments: dict[str, Any],
        reserved: dict[str, Any],
        extra: dict[str, str],
    ) -> Response:
        """Serve an observable query over plain HTTP or, when the client accepts it, direct SSE."""
        return await self.serve_http(request, self.hubs.performer(descriptor), context, arguments, reserved, extra)

    async def serve_http(
        self,
        request: Request,
        perform: QueryPerformer,
        context: ArcContext,
        arguments: dict[str, Any],
        reserved: dict[str, Any],
        extra: dict[str, str],
    ) -> Response:
        """:meth:`http` for any query performer, such as the health query."""
        execution = await perform(context, arguments)
        observable = execution.observable
        if observable is None:
            result = execution.result
            return self.host.json(context, request, result.status, result.to_wire(), **extra)

        if "text/event-stream" in request.headers.get("accept", "") and request.method.upper() == "GET":
            return self.direct_sse(context, execution)

        result = execution.result
        if result.is_ready or not _truthy(reserved.get("waitforfirstresult", "false")):
            await observable.close()
            return self._snapshot_response(request, context, result, extra)

        iterator = observable.subscribe()
        status = 200
        try:
            value = await asyncio.wait_for(iterator.__anext__(), timeout=self._wait_timeout(reserved))
            result = execution.emission(value)
            status = result.status
        except TimeoutError:
            result = QueryResult(correlation_id=context.correlation_id, is_ready=False)
            result.exception_messages.append("Timed out waiting for the first result")
            status = 408
        except StopAsyncIteration:
            result = QueryResult(correlation_id=context.correlation_id, is_ready=False)
            result.exception_messages.append("The stream completed without producing a result")
            status = 500
        finally:
            await _aclose(iterator)
            await observable.close()
        return self.host.json(context, request, status, result.to_wire(), **extra)

    def _snapshot_response(
        self, request: Request, context: ArcContext, result: QueryResult, extra: dict[str, str]
    ) -> Response:
        status = result.status
        wire = result.to_wire()
        if status == 202 and not result.has_exceptions:
            default_timeout = self._wait_timeout({})
            wire["notReadyHint"] = (
                "No result is available for this request yet. Repeat the request with the query-string parameter "
                "'waitForFirstResult=true' to wait for the first available result "
                f"('waitForFirstResultTimeout=<seconds>' overrides the {default_timeout:g}-second default)."
            )
        return self.host.json(context, request, status, wire, **extra)

    def _wait_timeout(self, reserved: dict[str, Any]) -> float:
        default = self.arc.options.observable_wait_timeout_seconds
        raw = reserved.get("waitforfirstresulttimeout")
        try:
            timeout = float(raw) if raw not in (None, "") else default
        except (TypeError, ValueError):
            timeout = default
        return max(0.0, min(timeout, MAX_WAIT_SECONDS))

    def direct_sse(self, context: ArcContext, execution: QueryExecution) -> Response:
        """Stream every emission of ``execution`` as ``data: <query result>\\n\\n`` until the client leaves."""
        observable = execution.observable
        assert observable is not None
        pump: dict[str, asyncio.Task[None]] = {}

        async def run(stream: EventStream) -> None:
            iterator = observable.subscribe()
            try:
                async for value in iterator:
                    if not stream.put(execution.emission(value).to_wire()):
                        return
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001
                stream.put(_failure(self.arc, context, error).to_wire())
            finally:
                await _aclose(iterator)
                await observable.close()
            stream.end()

        async def start(stream: EventStream) -> None:
            pump["task"] = asyncio.ensure_future(run(stream))

        async def close() -> None:
            self.hubs.untrack(end)
            task = pump.get("task")
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        stream = EventStream(
            {self.arc.options.correlation_header: str(context.correlation_id)}, on_start=start, on_close=close
        )
        end = stream.end
        self.hubs.track(end)
        return stream

    async def direct_websocket(self, websocket: WebSocket, target: QueryDescriptor | QueryPerformer) -> None:
        """Serve an observable query over a WebSocket upgraded on its route."""
        context = await build_context(self.arc, websocket)
        if isinstance(context, AuthenticationFailed):
            await websocket.close(code=1008)
            return
        reserved, arguments = split_query_string(websocket.query_params)
        query_context, error = query_context_from(
            reserved.get("page"), reserved.get("pagesize"), reserved.get("sortby"), reserved.get("sortdirection")
        )
        context.query = query_context
        await websocket.accept()
        lock = asyncio.Lock()

        async def send(message: dict[str, Any]) -> bool:
            if websocket.application_state != WebSocketState.CONNECTED:
                return False
            try:
                async with lock:
                    await websocket.send_text(dumps(message).decode())
            except (WebSocketDisconnect, RuntimeError, OSError):
                return False
            return True

        if error:
            result = QueryResult(correlation_id=context.correlation_id)
            result.validation_results.append(ValidationResult.error(error, reason="malformedRequest"))
            await send({"type": "Data", "data": result.to_wire()})
            await websocket.close()
            return

        execution = await self._performer(target)(context, arguments)
        observable = execution.observable
        if observable is None:
            await send({"type": "Data", "data": execution.result.to_wire()})
            await websocket.close()
            return

        async def pump() -> None:
            iterator = observable.subscribe()
            try:
                async for value in iterator:
                    if not await send({"type": "Data", "data": execution.emission(value).to_wire()}):
                        return
            except asyncio.CancelledError:
                raise
            except Exception as failure:  # noqa: BLE001
                await send({"type": "Data", "data": _failure(self.arc, context, failure).to_wire()})
            finally:
                await _aclose(iterator)
                await observable.close()

        stopped = asyncio.Event()
        self.hubs.track(stopped.set)
        task = asyncio.ensure_future(pump())
        stopping = asyncio.ensure_future(stopped.wait())
        receiving: asyncio.Future[Any] | None = None
        try:
            while True:
                receiving = asyncio.ensure_future(websocket.receive())
                done, _ = await asyncio.wait({receiving, stopping}, return_when=asyncio.FIRST_COMPLETED)
                if receiving not in done:
                    break
                message = receiving.result()
                receiving = None
                if message["type"] == "websocket.disconnect":
                    break
                text = message.get("text")
                if text is None:
                    continue
                if len(text.encode("utf-8")) > MAX_WEBSOCKET_MESSAGE_BYTES:
                    await websocket.close(code=1009)
                    break
                await self._direct_message(text, send)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            self.hubs.untrack(stopped.set)
            for pending in (receiving, stopping, task):
                if pending is not None:
                    pending.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if websocket.application_state == WebSocketState.CONNECTED:
                try:
                    await websocket.close(code=1001)
                except (RuntimeError, OSError):  # pragma: no cover
                    pass

    @staticmethod
    async def _direct_message(text: str, send: Any) -> None:
        try:
            parsed = json.loads(text)
        except ValueError:
            return
        if isinstance(parsed, dict) and parsed.get("type") == "Ping":
            timestamp = parsed.get("timestamp")
            if not isinstance(timestamp, int) or isinstance(timestamp, bool):
                timestamp = int(time.time() * 1000)
            await send({"type": "Pong", "timestamp": timestamp})

    async def hub_websocket(self, websocket: WebSocket) -> None:
        await self.hubs.websocket(websocket)

    async def sse_hub(self, request: Request, path: str, method: str) -> Response | None:
        return await self.hubs.sse(request, path, method)


def _failure(arc: Arc, context: ArcContext, error: BaseException) -> QueryResult:
    result = QueryResult(correlation_id=context.correlation_id)
    result.exception_messages.append(redacted_error(arc, error))
    return result


async def _aclose(iterator: Any) -> None:
    close = getattr(iterator, "aclose", None)
    if close is not None:
        try:
            await close()
        except Exception:  # noqa: BLE001
            pass
