# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The multiplexed observable query hubs: ``/.cratis/queries/ws`` and ``/.cratis/queries/sse``.

Both carry many subscriptions over one connection, with the message envelope of the Arc HTTP contract: ``type`` is
one of ``Subscribe``, ``Unsubscribe``, ``QueryResult``, ``Unauthorized``, ``Error``, ``Ping``, ``Pong`` and
``Connected``, beside ``queryId``, ``revision``, ``payload``, ``timestamp``, ``keepAliveIntervalMs`` and
``supportsSubscriptionRevisions``.

* The WebSocket hub reads ``Subscribe``/``Unsubscribe``/``Ping`` messages and writes everything else.
* The SSE hub streams from ``GET /.cratis/queries/sse``; ``POST /.cratis/queries/sse/subscribe`` and
  ``/unsubscribe`` carry the ``connectionId`` of the stream. A control request for an unknown connection, or from a
  caller other than the one that opened the stream (compared on principal id and authentication state, as Arc on
  .NET does), answers 404. If enabled, the SSE GET can also carry an initial subscription in ``subscribe``.

Every subscription runs through the ordinary query pipeline with the context of the request that subscribed, and
is authorized on its own: a denied one ends with ``Unauthorized`` for its ``queryId``
without disturbing the others. Revisions order the operations of a ``queryId``: a duplicate is idempotent, a stale
one is ignored, and an unsubscribe tombstone wins over a delayed subscribe of the same revision.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeGuard

from starlette.requests import Request
from starlette.responses import Response
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from ..change_sets import ChangeSetShaper, TransferMode
from ..context import ArcContext
from ..pipeline import QueryExecution
from ..query_health import QUERY_HEALTH_NAME, QUERY_HEALTH_ROUTE, QueryHealthTracker, SubscriptionClientInfo
from ..query_health import SubscriptionMetadata as HealthSubscription
from ..results import QueryResult
from ..wire import dumps
from ._sse_subscribe import decode_initial_subscription, initial_subscription_too_large, trusts_initial_subscription
from .request import AuthenticationFailed, build_context, query_context_from
from .routes import HttpRoute, WebSocketRoute

if TYPE_CHECKING:
    from ..application import Arc
    from ..descriptors import QueryDescriptor
    from .asgi import ArcHost

__all__ = [
    "MAX_REVISION",
    "MAX_WEBSOCKET_MESSAGE_BYTES",
    "EventStream",
    "Hubs",
    "QueryPerformer",
    "SubscriptionStates",
    "redacted_error",
]

logger = logging.getLogger("cratis_arc")

MAX_REVISION = 9_007_199_254_740_991
"""The largest revision a client may send: the JavaScript safe-integer limit."""

MAX_WEBSOCKET_MESSAGE_BYTES = 64 * 1024
TOMBSTONE_RETENTION_SECONDS = 120.0
MAX_RETAINED_TOMBSTONES = 1024

QueryPerformer = Callable[[ArcContext, dict[str, Any]], Awaitable[QueryExecution]]
"""Performs a query for a context and string arguments: the pipeline for a declared query, or the health query."""


def is_valid_revision(revision: Any) -> bool:
    """``None``, or a positive integer no greater than :data:`MAX_REVISION`."""
    if revision is None:
        return True
    return isinstance(revision, int) and not isinstance(revision, bool) and 0 < revision <= MAX_REVISION


def _now_ms() -> int:
    return int(time.time() * 1000)


def _message(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, **{k: v for k, v in fields.items() if v is not None}}


def redacted_error(arc: Arc, error: BaseException) -> str:
    """The message of a failed stream: its detail in Development, a generic message elsewhere."""
    logger.exception("An observable query subscription failed", exc_info=error)
    if arc.options.is_development:
        return str(error) or type(error).__name__
    return "An error occurred while processing the request."


# -- revisions ----------------------------------------------------------------------------------------------------


class Operation:
    """One subscribe operation for a ``queryId``: the task that serves it, until it is replaced or ends."""

    def __init__(self, revision: int | None) -> None:
        self.revision = revision
        self.task: asyncio.Task[None] | None = None
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True
        if self.task is not None and self.task is not asyncio.current_task():
            self.task.cancel()


class _State:
    def __init__(self) -> None:
        self.operation: Operation | None = None
        self.revision: int | None = None
        self.revision_aware = False
        self.tombstoned_at: float | None = None

    @property
    def is_tombstone(self) -> bool:
        return self.tombstoned_at is not None


class SubscriptionStates:
    """The subscriptions of one hub connection, ordered by revision (the rules of Arc on .NET).

    * A subscribe with a revision at or below the latest seen for its ``queryId`` is ignored.
    * Once a ``queryId`` uses revisions, revision-less operations for it are ignored.
    * An unsubscribe with a revision leaves a tombstone so a delayed subscribe of that revision cannot resurrect it.
      Tombstones are kept for two minutes, at most 1024 of them.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._states: dict[str, _State] = {}
        self._clock = clock

    @property
    def active(self) -> dict[str, Operation]:
        """The current operation of every live subscription."""
        return {k: s.operation for k, s in self._states.items() if s.operation is not None and not s.is_tombstone}

    def try_subscribe(self, query_id: str, revision: int | None) -> Operation | None:
        """A new operation that replaces the current one, or ``None`` when the subscribe is stale or a duplicate."""
        self._cleanup()
        state = self._states.setdefault(query_id, _State())
        if revision is not None:
            if state.revision_aware and state.revision is not None and revision <= state.revision:
                return None
            state.revision_aware = True
            state.revision = revision
        elif state.revision_aware:
            return None
        replaced, state.operation = state.operation, Operation(revision)
        state.tombstoned_at = None
        if replaced is not None:
            replaced.cancel()
        return state.operation

    def try_unsubscribe(self, query_id: str, revision: int | None) -> bool:
        """End a subscription. Returns ``False`` when the unsubscribe is stale."""
        self._cleanup()
        if revision is None:
            state = self._states.get(query_id)
            if state is None or state.revision_aware:
                return False
            operation, state.operation = state.operation, None
            self._states.pop(query_id, None)
        else:
            state = self._states.setdefault(query_id, _State())
            if state.revision_aware and state.revision is not None:
                if revision < state.revision:
                    return False
                if revision == state.revision and state.is_tombstone:
                    return True
            state.revision_aware = True
            state.revision = revision
            state.tombstoned_at = self._clock()
            operation, state.operation = state.operation, None
        if operation is not None:
            operation.cancel()
        return True

    def is_current(self, query_id: str, operation: Operation) -> bool:
        state = self._states.get(query_id)
        return state is not None and state.operation is operation and not state.is_tombstone

    def terminate(self, query_id: str, operation: Operation) -> None:
        """End ``operation`` if it is still the current one, remembering its revision."""
        state = self._states.get(query_id)
        if state is None or state.operation is not operation:
            return
        state.operation = None
        if state.revision_aware:
            state.tombstoned_at = self._clock()
        else:
            self._states.pop(query_id, None)
        operation.cancel()

    def dispose(self) -> list[asyncio.Task[None]]:
        """End every subscription; returns their tasks so the caller can wait for them to finish."""
        tasks = []
        for state in self._states.values():
            if state.operation is not None:
                if state.operation.task is not None:
                    tasks.append(state.operation.task)
                state.operation.cancel()
                state.operation = None
        self._states.clear()
        return tasks

    def _cleanup(self) -> None:
        now = self._clock()
        tombstones = []
        for query_id, state in list(self._states.items()):
            if state.tombstoned_at is None:
                continue
            if now - state.tombstoned_at >= TOMBSTONE_RETENTION_SECONDS:
                del self._states[query_id]
            else:
                tombstones.append((state.tombstoned_at, query_id))
        if len(tombstones) > MAX_RETAINED_TOMBSTONES:
            for _, query_id in sorted(tombstones)[: len(tombstones) - MAX_RETAINED_TOMBSTONES]:
                del self._states[query_id]


# -- Server-Sent Events -------------------------------------------------------------------------------------------

_END = object()


class EventStream(Response):
    """A ``text/event-stream`` response fed through :meth:`put`; each item is written as ``data: <json>\\n\\n``.

    Unlike a streaming generator, it notices the client leaving while it waits for the next frame and always runs
    ``on_close``, so the subscriptions behind it end promptly. ``keep_alive`` returns a frame to send after that many
    seconds of silence. ``on_first_frame_sent`` runs once, after the first successful write.
    """

    media_type = "text/event-stream"

    def __init__(
        self,
        headers: dict[str, str] | None = None,
        *,
        on_start: Callable[[EventStream], Awaitable[None]] | None = None,
        on_close: Callable[[], Awaitable[None]] | None = None,
        on_first_frame_sent: Callable[[], None] | None = None,
        keep_alive: tuple[float, Callable[[], Any]] | None = None,
    ) -> None:
        merged = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", **(headers or {})}
        super().__init__(None, status_code=200, headers=merged)
        # A stream has no length: the `content-length: 0` Starlette adds for an empty body makes servers end it.
        self.raw_headers = [(k, v) for k, v in self.raw_headers if k != b"content-length"]
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self._on_start = on_start
        self._on_close = on_close
        self._on_first_frame_sent = on_first_frame_sent
        self._keep_alive = keep_alive
        self.closed = False

    def put(self, item: Any) -> bool:
        """Queue a message (encoded as JSON). Returns ``False`` once the stream has ended."""
        if self.closed:
            return False
        self._queue.put_nowait(item)
        return True

    def end(self) -> None:
        """End the stream after the queued messages."""
        if not self.closed:
            self._queue.put_nowait(_END)

    async def _next(self) -> Any:
        if self._keep_alive is None or self._keep_alive[0] <= 0:
            return await self._queue.get()
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=self._keep_alive[0])
        except TimeoutError:
            return self._keep_alive[1]()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
        disconnected = asyncio.ensure_future(_wait_for_disconnect(receive))
        first_frame_sent = self._on_first_frame_sent
        client_left = False
        try:
            if self._on_start is not None:
                await self._on_start(self)
            while True:
                pending = asyncio.ensure_future(self._next())
                done, _ = await asyncio.wait({pending, disconnected}, return_when=asyncio.FIRST_COMPLETED)
                if pending not in done:
                    pending.cancel()
                    client_left = True
                    break
                item = pending.result()
                if item is _END:
                    break
                try:
                    frame = b"data: " + dumps(item) + b"\n\n"
                    await send({"type": "http.response.body", "body": frame, "more_body": True})
                except OSError:
                    client_left = True
                    break
                if first_frame_sent is not None and not disconnected.done():
                    first_frame_sent()
                    first_frame_sent = None
        finally:
            self.closed = True
            disconnected.cancel()
            if self._on_close is not None:
                await self._on_close()
        if not client_left:
            try:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
            except OSError:  # pragma: no cover
                pass


async def _wait_for_disconnect(receive: Receive) -> None:
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return


# -- sessions -----------------------------------------------------------------------------------------------------


@dataclass
class _Subscription:
    query_id: str
    revision: int | None
    request: dict[str, Any]
    context: ArcContext
    operation: Operation
    established: asyncio.Event = field(default_factory=asyncio.Event)
    unauthorized: bool = False


class _Session:
    """One hub connection: its subscriptions and how to write to it."""

    def __init__(
        self,
        connection_id: str,
        protocol: str,
        context: ArcContext,
        write: Callable[[dict[str, Any]], Awaitable[bool]],
    ) -> None:
        self.connection_id = connection_id
        self.protocol = protocol
        self.context = context
        self.write = write
        self.subscriptions = SubscriptionStates()
        self.owner = (context.principal.id, context.principal.is_authenticated)
        self.stopped = asyncio.Event()

    async def send(self, subscription: _Subscription, message: dict[str, Any]) -> bool:
        if not self.subscriptions.is_current(subscription.query_id, subscription.operation):
            return False
        return await self.write(message)


class Hubs:
    """The multiplexed hubs and the query health route of an Arc host."""

    def __init__(self, arc: Arc, host: ArcHost) -> None:
        self.arc = arc
        self.host = host
        self.health = QueryHealthTracker()
        self._sessions: dict[str, _Session] = {}
        self._closers: set[Callable[[], None]] = set()
        self._closing = False
        if not any(isinstance(r, HttpRoute) and r.path == QUERY_HEALTH_ROUTE for r in arc.http_routes):
            arc.add_route(HttpRoute(QUERY_HEALTH_ROUTE, ("GET", "QUERY"), _health_http))
            arc.add_route(WebSocketRoute(QUERY_HEALTH_ROUTE, _health_websocket))

    @property
    def keep_alive_seconds(self) -> float:
        return max(0, self.arc.options.observable_keep_alive_ms) / 1000

    # -- lifetime -------------------------------------------------------------------------------------------------

    def track(self, closer: Callable[[], None]) -> None:
        """Call ``closer`` when the hubs close: how direct streams and sockets end on shutdown."""
        self._closers.add(closer)

    def untrack(self, closer: Callable[[], None]) -> None:
        self._closers.discard(closer)

    async def close(self) -> None:
        """End every connection and subscription: on shutdown."""
        self._closing = True
        for session in list(self._sessions.values()):
            session.stopped.set()
            await _wait_all(session.subscriptions.dispose())
        for closer in list(self._closers):
            closer()
        await self.health.subject.close()

    # -- queries --------------------------------------------------------------------------------------------------

    def performer(self, descriptor: QueryDescriptor) -> QueryPerformer:
        async def perform(context: ArcContext, arguments: dict[str, Any]) -> QueryExecution:
            return await self.arc.query_pipeline.perform(descriptor, arguments, context)

        return perform

    async def perform_health(self, context: ArcContext, arguments: dict[str, Any]) -> QueryExecution:
        """The health query: an observable of the current :class:`QueryHealthTracker` snapshot."""
        _ = arguments
        execution = QueryExecution(result=QueryResult(correlation_id=context.correlation_id), context=context)
        if not self.arc.options.query_health.allows(context):
            execution.result.is_authorized = False
            execution.result.authorization_failure_reason = "Query health requires an authorized caller."
            return execution
        execution.observable = self.health.subject
        execution.result = execution.emission(self.health.snapshot())
        return execution

    def performer_for(self, query_name: str, route: Any = None) -> QueryPerformer | None:
        """The query a subscription names: by fully qualified name (case-insensitive), else by its ``route``.

        The route fallback serves clients that send a class name rather than the backend name, such as the
        ``ObserveAvailableParts`` query of ``@cratis/arc``.
        """
        if query_name.lower() == QUERY_HEALTH_NAME.lower():
            return self.perform_health
        try:
            return self.performer(self.arc.query(query_name))
        except KeyError:
            pass
        if not isinstance(route, str) or not route:
            return None
        wanted = route.split("?", 1)[0].rstrip("/").lower()
        if wanted == QUERY_HEALTH_ROUTE:
            return self.perform_health
        for descriptor in self.arc.queries:
            if descriptor.route.rstrip("/").lower() == wanted:
                return self.performer(descriptor)
        return None

    # -- WebSocket hub --------------------------------------------------------------------------------------------

    async def websocket(self, websocket: WebSocket) -> None:
        """Serve ``/.cratis/queries/ws``."""
        context = await build_context(self.arc, websocket)
        if isinstance(context, AuthenticationFailed) or self._closing:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        lock = asyncio.Lock()
        last_sent = [time.monotonic()]

        async def write(message: dict[str, Any]) -> bool:
            if websocket.application_state != WebSocketState.CONNECTED:
                return False
            try:
                async with lock:
                    await websocket.send_text(dumps(message).decode())
            except (WebSocketDisconnect, RuntimeError, OSError):
                return False
            last_sent[0] = time.monotonic()
            return True

        session = _Session(f"ws-{uuid.uuid4()}", "WebSocket", context, write)
        self._sessions[session.connection_id] = session
        keep_alive: asyncio.Task[None] | None = None
        receiving: asyncio.Future[Any] | None = None
        stopping = asyncio.ensure_future(session.stopped.wait())
        try:
            await write(self._connected(session.connection_id))
            keep_alive = asyncio.ensure_future(self._keep_alive(session, last_sent))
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
                await self._websocket_message(session, text)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            for task in (keep_alive, receiving, stopping):
                if task is not None:
                    task.cancel()
            await self._end_session(session)
            if websocket.application_state == WebSocketState.CONNECTED:
                try:
                    await websocket.close(code=1001)
                except (RuntimeError, OSError):  # pragma: no cover
                    pass

    async def _websocket_message(self, session: _Session, text: str) -> None:
        try:
            message = json.loads(text)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if kind == "Subscribe":
            request = message.get("payload") if isinstance(message.get("payload"), dict) else message.get("request")
            query_id = message.get("queryId")
            if query_id is not None and not isinstance(query_id, str):
                return
            self.subscribe(session, query_id or str(uuid.uuid4()), message.get("revision"), request, session.context)
        elif kind == "Unsubscribe":
            query_id = message.get("queryId")
            revision = message.get("revision")
            if isinstance(query_id, str) and query_id and is_valid_revision(revision):
                session.subscriptions.try_unsubscribe(query_id, revision)
        elif kind == "Ping":
            timestamp = message.get("timestamp")
            echoed = timestamp if isinstance(timestamp, int) and not isinstance(timestamp, bool) else _now_ms()
            await session.write(_message("Pong", timestamp=echoed))
            self.health.record_pong_received(session.connection_id)

    async def _keep_alive(self, session: _Session, last_sent: list[float]) -> None:
        interval = self.keep_alive_seconds
        if interval <= 0:
            return
        while True:
            remaining = last_sent[0] + interval - time.monotonic()
            if remaining > 0:
                await asyncio.sleep(remaining)
                continue
            if not await session.write(_message("Ping", timestamp=_now_ms())):
                await asyncio.sleep(interval)
            self.health.record_ping_sent(session.connection_id)

    def _connected(self, connection_id: str) -> dict[str, Any]:
        return {
            "type": "Connected",
            "payload": connection_id,
            "keepAliveIntervalMs": max(0, self.arc.options.observable_keep_alive_ms),
            "supportsSubscriptionRevisions": True,
        }

    async def _end_session(self, session: _Session) -> None:
        self._sessions.pop(session.connection_id, None)
        await _wait_all(session.subscriptions.dispose())
        self.health.remove_connection(session.connection_id)

    # -- SSE hub --------------------------------------------------------------------------------------------------

    async def sse(self, request: Request, path: str, method: str) -> Response | None:
        """Serve ``GET /.cratis/queries/sse`` and the ``subscribe``/``unsubscribe`` control POSTs."""
        if path == "/.cratis/queries/sse":
            return await self._sse_stream(request) if method == "GET" else None
        if method != "POST":
            return None
        context = await self.host.context_or_401(request)
        if isinstance(context, Response):
            return context
        ok, body = await self.host.read_json(request)
        if not ok or not isinstance(body, dict):
            return Response(status_code=400)
        connection_id, query_id, revision = body.get("connectionId"), body.get("queryId"), body.get("revision")
        if not isinstance(connection_id, str) or not isinstance(query_id, str):
            return Response(status_code=400)
        if not connection_id or not query_id or not is_valid_revision(revision):
            return Response(status_code=400)
        subscribing = path.endswith("/subscribe")
        if subscribing and not isinstance(body.get("request"), dict):
            return Response(status_code=400)
        session = self._sessions.get(connection_id)
        caller = (context.principal.id, context.principal.is_authenticated)
        if session is None or session.protocol != "SSE" or session.owner != caller:
            return Response(status_code=404)
        if not subscribing:
            session.subscriptions.try_unsubscribe(query_id, revision)
            return Response(status_code=200)
        subscription = self.subscribe(session, query_id, revision, body["request"], context)
        if subscription is None:
            return Response(status_code=200)
        await subscription.established.wait()
        return Response(status_code=401 if subscription.unauthorized else 200)

    async def _sse_stream(self, request: Request) -> Response:
        enabled = self.arc.options.single_request_subscribe
        values = request.query_params.getlist("subscribe")
        if values and not enabled:
            return Response(status_code=400)
        if values and not trusts_initial_subscription(request, self.arc.options.allowed_websocket_origins):
            return Response(status_code=403)

        context = await self.host.context_or_401(request)
        if isinstance(context, Response):
            return context

        initial = _read_initial_subscription(",".join(values)) if values else None
        if isinstance(initial, Response):
            return initial

        connection_id = str(uuid.uuid4())
        holder: dict[str, _Session] = {}

        async def start(stream: EventStream) -> None:
            async def write(message: dict[str, Any]) -> bool:
                return stream.put(message)

            session = _Session(connection_id, "SSE", context, write)
            holder["session"] = session
            self._sessions[connection_id] = session
            connected = self._connected(connection_id)
            if enabled:
                connected["supportsSingleRequestSubscribe"] = True
            stream.put(connected)
            if self._closing:
                stream.end()

        def subscribe_after_connected() -> None:
            if initial is not None and not self._closing:
                session = holder["session"]
                self.subscribe(session, *initial, session.context)

        async def close() -> None:
            self.untrack(end)
            if "session" in holder:
                await self._end_session(holder["session"])

        def ping() -> dict[str, Any]:
            self.health.record_ping_sent(connection_id)
            return _message("Ping", timestamp=_now_ms())

        stream = EventStream(
            {self.arc.options.correlation_header: str(context.correlation_id)},
            on_start=start,
            on_close=close,
            on_first_frame_sent=subscribe_after_connected if initial is not None else None,
            keep_alive=(self.keep_alive_seconds, ping),
        )
        end = stream.end
        self.track(end)
        return stream

    # -- subscriptions --------------------------------------------------------------------------------------------

    def subscribe(
        self, session: _Session, query_id: str, revision: Any, request: Any, context: ArcContext
    ) -> _Subscription | None:
        """Reserve and start a subscription; ``None`` when the request is ignored (invalid, stale or duplicate)."""
        if not _valid_query_request(request) or not is_valid_revision(revision):
            return None
        operation = session.subscriptions.try_subscribe(query_id, revision)
        if operation is None:
            return None
        subscription = _Subscription(query_id, revision, request, _subscription_context(context, request), operation)
        operation.task = asyncio.ensure_future(self._run(session, subscription))
        return subscription

    async def _run(self, session: _Session, subscription: _Subscription) -> None:
        query_id, revision, request = subscription.query_id, subscription.revision, subscription.request
        registered = False
        try:
            perform = self.performer_for(str(request["queryName"]), request.get("route"))
            if perform is None:
                await session.send(subscription, _error(subscription, f"Unknown query '{request['queryName']}'."))
                return
            execution = await perform(subscription.context, _arguments(request.get("arguments")))
            result = execution.result
            if not result.is_authorized:
                subscription.unauthorized = True
                await session.send(subscription, _message("Unauthorized", queryId=query_id, revision=revision))
                return
            if not result.is_valid:
                await session.send(subscription, _query_result(query_id, revision, result.to_wire()))
                return
            observable = execution.observable
            if observable is None:
                if result.is_success:
                    await session.send(subscription, _query_result(query_id, revision, result.to_wire()))
                else:
                    text = "; ".join(result.exception_messages) or "The query could not be performed."
                    await session.send(subscription, _error(subscription, text))
                return

            self.health.register_subscription(
                session.connection_id,
                session.protocol,
                HealthSubscription(query_id, str(request["queryName"]), _client_info(session, subscription.context)),
            )
            registered = True
            subscription.established.set()
            query = subscription.context.query
            ordered = query is not None and (query.sorting.is_sorted or query.paging.is_paged)
            shaper = ChangeSetShaper(
                TransferMode.parse(request.get("transferMode")), ordered=ordered, identity_key=observable.identity_key
            )
            iterator = observable.subscribe()
            try:
                async for value in iterator:
                    wire = shaper.shape(execution.emission(value).to_wire())
                    if not await session.send(subscription, _query_result(query_id, revision, wire)):
                        break
                    self.health.record_data_served(session.connection_id, query_id)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001
                await session.send(subscription, _error(subscription, redacted_error(self.arc, error)))
            finally:
                await _aclose(iterator)
                await observable.close()
        except asyncio.CancelledError:
            pass
        except Exception as error:  # noqa: BLE001
            await session.send(subscription, _error(subscription, redacted_error(self.arc, error)))
        finally:
            subscription.established.set()
            if registered:
                self.health.unregister_subscription(session.connection_id, query_id)
            session.subscriptions.terminate(query_id, subscription.operation)


def _read_initial_subscription(encoded: str) -> tuple[str, int | None, dict[str, Any]] | Response:
    if initial_subscription_too_large(encoded):
        return Response(status_code=414)
    body = decode_initial_subscription(encoded)
    if not isinstance(body, dict):
        return Response(status_code=400)
    query_id, revision, request = body.get("queryId"), body.get("revision"), body.get("request")
    if not _non_empty(query_id) or not is_valid_revision(revision) or not _valid_query_request(request):
        return Response(status_code=400)
    return query_id, revision, request


def _valid_query_request(request: Any) -> TypeGuard[dict[str, Any]]:
    return isinstance(request, dict) and _non_empty(request.get("queryName"))


def _non_empty(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and value != ""


def _arguments(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if v is not None}


def _subscription_context(context: ArcContext, request: dict[str, Any]) -> ArcContext:
    page_size = request.get("pageSize")
    page = request.get("page") if page_size is not None else None
    query, error = query_context_from(page, page_size, request.get("sortBy"), request.get("sortDirection"))
    if error:
        query, _ = query_context_from(page, page_size, request.get("sortBy"), None)
    return dataclasses.replace(context, correlation_id=uuid.uuid4(), query=query, items={})


def _client_info(session: _Session, context: ArcContext) -> SubscriptionClientInfo:
    headers = context.headers
    return SubscriptionClientInfo(
        protocol=session.protocol,
        remote_ip_address=headers.get("x-forwarded-for") or headers.get("x-real-ip") or "unknown",
        user_agent=headers.get("user-agent"),
        user_id=context.principal.name or context.principal.id or None,
    )


def _error(subscription: _Subscription, text: str) -> dict[str, Any]:
    return _message("Error", queryId=subscription.query_id, revision=subscription.revision, payload=text)


def _query_result(query_id: str, revision: int | None, wire: dict[str, Any]) -> dict[str, Any]:
    return _message("QueryResult", queryId=query_id, revision=revision, payload=wire)


async def _aclose(iterator: Any) -> None:
    close = getattr(iterator, "aclose", None)
    if close is None:
        return
    try:
        await close()
    except Exception:  # noqa: BLE001
        logger.debug("Closing an observable query stream failed", exc_info=True)


async def _wait_all(tasks: list[asyncio.Task[None]]) -> None:
    current = asyncio.current_task()
    pending = [t for t in tasks if t is not current and not t.done()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


# -- the health route ---------------------------------------------------------------------------------------------


async def _health_http(request: Request, host: Any) -> Response | None:
    context = await host.context_or_401(request)
    if isinstance(context, Response):
        return context
    is_query_method = request.method.upper() == "QUERY"
    extra = {"Cache-Control": "no-store"} if is_query_method else {}
    _, reserved, error = await host.query_request(request, context)
    if error:
        return Response(status_code=400)
    hubs: Hubs = host.observables.hubs
    return await host.observables.serve_http(request, hubs.perform_health, context, {}, reserved, extra)


async def _health_websocket(websocket: WebSocket, host: Any) -> None:
    hubs: Hubs = host.observables.hubs
    await host.observables.direct_websocket(websocket, hubs.perform_health)
