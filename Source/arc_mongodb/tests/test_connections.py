# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Tenancy and connection resolution, without a server (clients connect lazily)."""

from __future__ import annotations

import datetime as dt
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from arc_mongodb_fixtures.authors import Author
from cratis_arc import Arc
from cratis_arc_mongodb import (
    Collection,
    ConnectionRequest,
    ConnectionResolution,
    ConnectionResolutionError,
    Database,
    HttpResolver,
    Identity,
    MongoDB,
    ResolvedConnection,
    TemplateResolver,
)
from cratis_arc_mongodb.connections import parse_resolution
from pymongo import AsyncMongoClient

URL = "mongodb://localhost:27017"


async def test_default_tenant_uses_the_database_and_others_append_the_tenant() -> None:
    mongodb = MongoDB(url=URL, database="library")
    assert (await mongodb.connections.connect(None)).database == "library"
    assert (await mongodb.connections.connect("Default")).database == "library"
    assert (await mongodb.connections.connect("acme")).database == "library+acme"
    await mongodb.close()


async def test_database_resolver_replaces_the_naming() -> None:
    mongodb = MongoDB(url=URL, database="library", database_resolver=lambda t, m: f"{t or 'shared'}_{m.database}")
    assert (await mongodb.connections.connect("acme")).database == "acme_library"
    assert (await mongodb.connections.connect(None)).database == "shared_library"
    await mongodb.close()


def test_requires_url_and_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONGODB_URL", raising=False)
    with pytest.raises(ValueError, match="url"):
        MongoDB(database="library")
    with pytest.raises(ValueError, match="database"):
        MongoDB(url=URL)


def test_services_resolve_for_the_tenant_of_the_context() -> None:
    mongodb = MongoDB(url=URL, database="library")
    arc = Arc("Library", packages=["arc_mongodb_fixtures"]).use(mongodb)
    context = arc.context(tenant_id="acme")
    authors = context.resolve(Collection[Author])
    assert isinstance(authors, Collection)
    assert (authors.tenant, authors.document_type, authors.name) == ("acme", Author, "author")
    assert context.resolve(Database).tenant == "acme"
    assert context.resolve(MongoDB) is mongodb
    assert isinstance(context.resolve(AsyncMongoClient), AsyncMongoClient)
    assert mongodb.close in arc.shutdown


async def test_template_resolver_places_tenants_and_refuses_missing_values() -> None:
    template = TemplateResolver(connection_string="mongodb://{tenant}.db.example", database="{storage}-{tenant}")
    resolved = template(ConnectionRequest("MongoDB", "runtime", {"tenant": "acme"}))
    assert resolved == ResolvedConnection(connection_string="mongodb://acme.db.example", database="MongoDB-acme")
    with pytest.raises(ConnectionResolutionError, match="{region}"):
        TemplateResolver(database="{region}")(ConnectionRequest("MongoDB", "runtime", {"tenant": "acme"}))

    mongodb = MongoDB(url=URL, database="library", connection_resolution=ConnectionResolution(connection=template))
    connection = await mongodb.connections.connect(None)
    assert connection.database == "MongoDB-Default"
    assert connection.key.startswith("mongodb://Default.db.example|")
    await mongodb.close()


async def test_identity_answer_applies_on_top_and_clients_are_shared_per_identity() -> None:
    calls: list[ConnectionRequest] = []

    async def identity(request: ConnectionRequest) -> ResolvedConnection:
        calls.append(request)
        user = "shared" if request.scope["tenant"] in ("a", "b") else "other"
        return ResolvedConnection(identity=Identity(user, "secret"))

    mongodb = MongoDB(url=URL, database="library", connection_resolution=ConnectionResolution(identity=identity))
    a = await mongodb.connections.connect("a")
    b = await mongodb.connections.connect("b")
    c = await mongodb.connections.connect("c")
    await mongodb.connections.connect("a")
    assert a.client is b.client and a.client is not c.client
    assert [r.scope["tenant"] for r in calls] == ["a", "b", "c"]  # cached by tenant

    mongodb.connections.invalidate("a")
    await mongodb.connections.connect("a")
    assert len(calls) == 4
    await mongodb.close()


async def test_answers_expire_a_minute_early() -> None:
    calls = 0

    def connection(request: ConnectionRequest) -> ResolvedConnection:
        nonlocal calls
        calls += 1
        return ResolvedConnection(expires_at=dt.datetime.now(dt.UTC) + dt.timedelta(seconds=30))

    mongodb = MongoDB(url=URL, database="library", connection_resolution=ConnectionResolution(connection=connection))
    await mongodb.connections.connect(None)
    await mongodb.connections.connect(None)
    assert calls == 2
    await mongodb.close()


def test_parse_resolution_is_case_insensitive_and_strict() -> None:
    resolved = parse_resolution(
        json.dumps(
            {
                "ConnectionString": "mongodb://x",
                "DATABASE": "d",
                "identity": {"UserName": "u", "password": "p"},
                "expiresAt": "2030-01-01T00:00:00Z",
                "future": True,
            }
        )
    )
    assert resolved.connection_string == "mongodb://x" and resolved.database == "d"
    assert resolved.identity == Identity("u", "p")
    assert resolved.expires_at == dt.datetime(2030, 1, 1, tzinfo=dt.UTC)
    with pytest.raises(ConnectionResolutionError, match="JSON object"):
        parse_resolution("[]")


@pytest.fixture
def endpoint() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append({"body": body, "key": self.headers.get("x-api-key")})
            tenant = body["scope"]["tenant"]
            if tenant == "keep":
                self.send_response(204)
                self.end_headers()
                return
            if tenant == "broken":
                self.send_response(500)
                self.end_headers()
                return
            payload = json.dumps({"database": f"tenant-{tenant}"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/connections", received
    server.shutdown()
    server.server_close()


async def test_http_resolver_follows_the_contract(endpoint: tuple[str, list[dict[str, Any]]]) -> None:
    url, received = endpoint
    resolver = HttpResolver(url, headers={"x-api-key": "k"})
    mongodb = MongoDB(url=URL, database="library", connection_resolution=ConnectionResolution(connection=resolver))
    assert (await mongodb.connections.connect("acme")).database == "tenant-acme"
    assert received[0] == {
        "body": {"storage": "MongoDB", "purpose": "Runtime", "scope": {"tenant": "acme"}},
        "key": "k",
    }
    assert (await mongodb.connections.connect("keep")).database == "library+keep"
    with pytest.raises(ConnectionResolutionError, match="500"):
        await mongodb.connections.connect("broken")
    await mongodb.close()
