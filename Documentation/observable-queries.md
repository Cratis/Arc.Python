---
title: Observable queries
description: Return an Observable from an Arc for Python query and serve it as snapshots, Server-Sent Events, WebSockets and multiplexed hubs with change sets.
---

An observable query pushes its result again whenever the data changes. In Arc for Python, a query whose return annotation is `Observable[T]`, or that is an async generator, is observable. Arc serves it over every transport the Arc clients use, running each subscription through the normal query pipeline: availability, filters, authorization and argument binding apply to every subscriber.

## Return an observable

`ObservableSubject` holds a current value and pushes every new one, like `BehaviorSubject` in Arc on .NET:

```python
from cratis_arc import Observable, ObservableSubject, query, read_model

BOOKS: ObservableSubject[list[Book]] = ObservableSubject([])


@read_model
class Book(BaseModel):
    id: str
    title: str

    @query
    def observe_all() -> Observable[list[Book]]:
        return BOOKS


BOOKS.next([*BOOKS.value, Book(id="1", title="Dune")])  # every subscriber receives the new list
```

| Source | Use it for |
| --- | --- |
| `ObservableSubject(initial)` | A value you hold and update: `next(value)`, `complete()`, `on_close(callback)`. Without `initial`, the stream has no value until the first `next` |
| `observe(factory)` | An async generator function, called once per subscriber |
| An async generator query (`async def q(): yield ...`) | The same, declared directly; observable even without an `Observable` annotation |
| A subclass of `Observable` | Your own source: implement `subscribe()` and, for snapshots, `current()` |
| `Collection.observe()` from [MongoDB](mongodb.md) | A query re-run whenever the collection changes |

```python
import asyncio

from cratis_arc import Observable, observe, query


@query
def ticks() -> Observable[int]:
    async def count():
        for tick in range(10):
            yield tick
            await asyncio.sleep(1)

    return observe(count)
```

A slow subscriber receives the latest value, not every value in between. Paging and sorting the client asks for apply to each emission.

## Transports

The same route serves every transport:

| Request | Answers |
| --- | --- |
| `GET <route>` | A snapshot of the current value: `200`, or `202` with `isReady: false` when the stream has no value yet |
| `GET <route>?waitForFirstResult=true&waitForFirstResultTimeout=5` | Waits for the first value: `408` when the wait expires, `500` when the stream completes empty. The timeout defaults to `ArcOptions.observable_wait_timeout_seconds` (30) and is capped at 300 |
| `GET <route>` with `Accept: text/event-stream` | Direct Server-Sent Events: one `data: <query result>` frame per emission |
| A WebSocket upgrade on `<route>` | `{"type": "Data", "data": <query result>}` per emission; answers `{"type": "Ping", "timestamp": t}` with a `Pong` |
| `/.cratis/queries/ws` | The multiplexed WebSocket hub |
| `GET /.cratis/queries/sse` with `POST /.cratis/queries/sse/subscribe` and `/unsubscribe` | The multiplexed Server-Sent Events hub; `<Arc>` in React uses it by default |

The hubs carry many subscriptions over one connection, with the envelope of the [Arc HTTP contract](/arc/http-contract/): `Connected` (with the connection id, `keepAliveIntervalMs` and `supportsSubscriptionRevisions`), then `Subscribe`, `Unsubscribe`, `QueryResult`, `Unauthorized`, `Error`, `Ping` and `Pong`. A subscription names the query by its fully qualified name:

```json
{"type": "Subscribe", "queryId": "q1", "payload": {"queryName": "Library.Books.Book.ObserveAll", "arguments": {}, "transferMode": "delta"}}
```

- Each subscription is authorized on its own. A denied one gets `Unauthorized` for its `queryId`; the others continue.
- The WebSocket hub runs subscriptions as the caller who opened the connection. An SSE control request runs as its own caller, and only the caller who opened the stream may control it; anyone else gets `404`.
- Revisions order the operations of a `queryId`: a duplicate is idempotent, a stale one is ignored, and an unsubscribe wins over a delayed subscribe of the same revision.
- Messages larger than 64 KiB close a WebSocket with code `1009`.
- `ArcOptions.observable_keep_alive_ms` (25 000) sets the keep-alive interval; `0` turns it off.

### Single-request SSE subscribe

Opt in with `ArcOptions(single_request_subscribe=True)`. Open `GET /.cratis/queries/sse?subscribe=<base64url>` to start a subscription on the instance serving the stream. Encode the subscribe POST body as UTF-8 JSON and unpadded base64url, leaving out `connectionId` (the server ignores it if sent). Disabled or malformed requests return `400`; an encoded parameter longer than 4 KiB returns `414`. Base64url does not hide arguments: URLs may appear in access logs, so never put credentials or secrets in the subscription payload.

Browsers do not preflight credentialed GETs. When `Origin` is present, it must match the request's origin (the scheme and `Host` seen by ASGI, including the effective port) or an entry in `ArcOptions.allowed_websocket_origins`, such as `("https://ui.example.com",)`. Without `Origin`, the request is allowed unless `Sec-Fetch-Site` is `cross-site`. Rejected origins return `403`. Behind a reverse proxy, preserve the public `Host` and configure the ASGI server or trusted proxy middleware to set the public scheme; Arc does not read raw forwarded headers for this check. A configured `"*"` trusts any supplied `Origin`, so use explicit origins for credentialed deployments.

An enabled hub sends `Connected` with `supportsSingleRequestSubscribe: true` before the first query frame. The subscription uses the GET's caller, tenant and rehearsal. A query denial then emits `Unauthorized` without query data; the stream is already open. Close the stream to cancel the subscription. If the capability is absent, use the legacy subscribe POST. POST subscribe and unsubscribe still require instance affinity.

## Change sets

On the hubs, a subscription chooses a `transferMode`:

| Mode | Each message carries |
| --- | --- |
| `full` | The whole snapshot, without a change set |
| `delta` | The first snapshot, then only a `changeSet` of `added`, `replaced` and `removed` items |
| anything else, or none | The snapshot and a `changeSet` |

Items are matched by their `id` (any case), or by the key an observable names in `identity_key`:

```python
BOOKS: ObservableSubject[list[Book]] = ObservableSubject([], identity_key="isbn")
```

A collection whose items carry no identity is always sent as a snapshot. A sorted or paged subscription in `delta` mode falls back to the snapshot whenever appending the added items would not reproduce the order. The generated `useChangeStream` hook consumes change sets in React.

## Query health

`/.cratis/queries/health` is itself an observable query, `Cratis.Arc.Queries.QueryHealth.ObserveHealth`, listing the hubs' live connections and subscriptions. It reports connection ids, remote addresses, user agents and user identities, so outside Development it requires an authenticated caller. Restrict it further with `ArcOptions(query_health=QueryHealthOptions(roles=("Operator",)))`; see [Configuration](configuration.md).

## Closing

When the last subscriber of an `ObservableSubject` leaves, its `on_close` callbacks run, so whatever feeds it can stop. When the application shuts down, every hub connection, stream and socket is ended.

## Related

- [Queries](queries.md): arguments, routes, paging and sorting.
- [MongoDB](mongodb.md): observable queries over change streams.
- The shared [Arc frontend documentation](/arc/frontend/) for the React hooks.
