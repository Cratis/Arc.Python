---
title: MongoDB
description: Store Arc for Python read models in tenant-aware MongoDB collections, page and sort in the database, and push observable queries from change streams.
---

`cratis-arc-mongodb` stores read models in MongoDB for Arc for Python: tenant-aware collections, paging and sorting
in the database, and [observable queries](observable-queries.md) over change streams. It uses PyMongo's native
asyncio API (`pymongo.AsyncMongoClient`) and does not need Chronicle.

## Install

The packages are not on PyPI yet. Install them from GitHub:

```bash
pip install "cratis-arc @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc"
pip install "cratis-arc-mongodb @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc_mongodb"
```

Observable queries need change streams, so MongoDB must be a replica set (or a sharded cluster). A single node
started with `--replSet` is enough:

```bash
docker run -d -p 27017:27017 mongo:8 --replSet rs0
docker exec <container> mongosh --eval 'rs.initiate({_id: "rs0", members: [{_id: 0, host: "localhost:27017"}]})'
```

Without Docker, `scripts/start-mongo.sh` downloads `mongod`, starts a one-node replica set and prints the URL:
`eval "$(Source/arc_mongodb/scripts/start-mongo.sh)"`.

## Configure

```python
from cratis_arc import Arc
from cratis_arc_mongodb import MongoDB

arc = Arc("Library", packages=["library"])
arc.use(MongoDB(url="mongodb://localhost:27017/?replicaSet=rs0", database="library"))
```

| Option | Default | |
| --- | --- | --- |
| `url` | `MONGODB_URL` | The connection string. Keep credentials out of source control |
| `database` | required | The database of the default tenant |
| `naming_policy` | `"camel_case"` | `"camel_case"`, `"snake_case"`, `"as_declared"` or a `NamingPolicy` |
| `direct_connection` | the connection string decides | Connect to the one server given instead of discovering the replica set |
| `database_resolver` | `database` / `database+tenant` | `(tenant, mongodb) -> name` |
| `server_resolver` | `url` | `(mongodb) -> connection string` |
| `connection_resolution` | none | Where to connect and as whom, per tenant ([below](#place-tenants-on-their-own-servers)) |
| `max_pool_size` | the driver's | Connections per server and identity |
| `poll_interval` | none | Seconds between re-runs of observable queries when the server has no change streams |
| `client_options` | none | More keyword arguments for `AsyncMongoClient` |

The clients are closed when the application shuts down.

## Use a collection

Declare a `Collection[T]` parameter on a query, a command handler, `provide` or a validator. The tenant of the
operation picks the database.

```python
from cratis_arc import command, query, read_model
from cratis_arc_mongodb import Collection


@read_model
class Author(BaseModel):
    id: AuthorId
    first_name: str
    born: date | None = None

    @query
    async def all_authors(authors: Collection[Author]) -> list[Author]:
        return authors.query(sort="first_name")  # paged and sorted in MongoDB

    @query
    async def born_before(year: int, authors: Collection[Author]) -> list[Author]:
        return await authors.find({"born": {"$lt": date(year, 1, 1)}}, sort="-born")


@command
class RegisterAuthor(BaseModel):
    first_name: str

    async def handle(self, authors: Collection[Author]) -> AuthorId:
        author_id = AuthorId(uuid4())
        await authors.insert(Author(id=author_id, first_name=self.first_name))
        return author_id
```

| Method | |
| --- | --- |
| `find(filter, sort=, skip=, limit=)`, `find_one(filter)`, `find_by_id(id)`, `count(filter)` | Typed reads |
| `insert(doc)`, `insert_many(docs)` | `DuplicateKeyError` when the id or a unique index is taken |
| `upsert(doc)`, `replace(doc)` | Replace by id; `replace` returns whether the document was there |
| `update(id, {"$set": {...}})`, `delete(id)`, `delete_many(filter)` | |
| `query(filter, sort=)` | A result that pages and sorts in MongoDB from the client's `page`, `pageSize`, `sortBy`, `sortDirection` |
| `observe(filter, sort=)`, `observe_one(filter)`, `observe_by_id(id)` | Observable results, see below |
| `create_index("first_name", unique=True)` | Uses the `schema` purpose of connection resolution |
| `get()` | The driver's `AsyncCollection` |

Filters, sorts and updates are written with Python field names (wire names work too) and Python values:
`id` becomes `_id`, `first_name` becomes `firstName`, a UUID, date, enum or concept is converted as it is stored.
`$and`, `$or` and `$nor` are translated clause by clause; other `$` keys and names the type does not declare pass
through as raw MongoDB. A sort is `"name"`, `"-name"`, `[("name", 1), ("born", -1)]` or `{"name": "desc"}`.

`Database` resolves the tenant's database (`await database.get()` for the driver's), `MongoDB` the extension itself
(`mongodb.collection(Author, tenant="acme")` for jobs and startup code), and `AsyncMongoClient` the client of the
configured server, without tenant resolution.

## Documents

A document is a Pydantic model or a dataclass. The conventions match Arc on .NET, so both can share a database,
including the read models Chronicle projects:

| Python | Stored as |
| --- | --- |
| `str`, `int`, `float`, `bool` | the same |
| `uuid.UUID` | binary subtype 4 (the standard UUID representation) |
| `datetime` | a UTC date time, to the millisecond (a naive value is taken to be UTC) |
| `date` | a UTC date time at noon of the day |
| `time` | a UTC date time on 1970-01-01 |
| `timedelta` | the .NET `TimeSpan` text, `[-][d.]hh:mm:ss[.fffffff]` |
| `Decimal` | `Decimal128` |
| an `Enum` | its value |
| a concept (`@concept`) | the primitive it wraps |
| a model or dataclass | an embedded document |
| `list`, `tuple`, `set` | an array; a missing or `null` array reads as empty |

The field `id` is stored as `_id`, and the collection is named from the type by the naming policy (`Author` lives in
`author`). Say otherwise with `@document`:

```python
from cratis_arc_mongodb import document


@document(collection="writers", id="author_id")
class Writer(BaseModel):
    author_id: str
    name: str
```

Members a type does not declare are ignored when reading. Changing the naming policy does not rename what is stored.

## Tenancy

The tenant of the request (see [Tenancy](tenancy.md)) is a database: the default tenant uses
`database`, a tenant `acme` uses `database+acme`, which lines up with the database Chronicle projects into when the
event store is named like the database. Replace the naming with `database_resolver`:

```python
MongoDB(url=url, database="library", database_resolver=lambda tenant, m: f"{tenant or 'shared'}_{m.database}")
```

Naming a database is not authorizing the caller to use it: resolve the tenant safely and check membership in a
policy. Changing the naming of a database in use is a data migration.

## Rehearsals and branches

In a [rehearsal](rehearsals.md#read-models-in-a-rehearsal), a `Collection[T]` reads the rehearsal's read models, `{collection}~{rehearsal}`, on top of production's, less what the rehearsal removed. Writes go to production's collection. Outside a request, `mongodb.collection(Author, rehearsal="Staging")` reads through a rehearsal.

A `Collection[T]` or `Database` Arc gives the work reads through the overlay current at each read, `current_read_model_overlay()`: one entered with `enter_read_model_overlay(...)`, such as a [branch's](rehearsals.md#branches), otherwise the rehearsal the work runs in. Any `ReadModelOverlay` can also be given directly:

```python
from cratis_arc.rehearsals import ReadModelOverlay

simulated = mongodb.collection(Price, overlay=ReadModelOverlay.for_branch("simulation-42", None, fork_point=1200))
```

An observation keeps the overlay of the work that started it. When your Chronicle keeps what a rehearsal or branch removed elsewhere, give `MongoDB` one locator:

- `tombstones=` receives `(tenant, suffix, mongodb)`. The suffix is a plain string: the lowercased rehearsal name for a rehearsal alone, or the layer suffix for a branch.
- `layer_tombstones=` receives `(tenant, layer, mongodb)`. The layer is the `ReadModelOverlayLayer` the read uses.

Return a `TombstoneLocation`, or `None` when there are no tombstones to read. Without a locator, Arc looks in Chronicle's usual location. Move v1.5 locators that use layer fields such as `branch` or `rehearsal` to `layer_tombstones=`.

## Place tenants on their own servers

`connection_resolution` tells Arc where to connect and as whom, per tenant, with the
[connection resolution contract](/arc/connection-resolution-contract/)
shared by every Arc. There are two slots, `connection` and `identity`; each takes a `TemplateResolver`, an
`HttpResolver` or an async callable `(ConnectionRequest) -> ResolvedConnection | None`:

```python
from cratis_arc_mongodb import ConnectionResolution, HttpResolver, TemplateResolver

MongoDB(
    url="mongodb://cluster.example",
    database="library",
    connection_resolution=ConnectionResolution(
        connection=TemplateResolver(database="tenant-{tenant}"),
        identity=HttpResolver("https://platform.example/connections", headers={"x-api-key": key}),
        cache_duration=300,
    ),
)
```

Answers are cached in memory by purpose and tenant, never by credential, until one minute before their `expiresAt`
(else for `cache_duration` seconds). A connection that fails to authenticate drops its cached answer so the next
attempt picks up rotated credentials. Clients are shared per server and identity, never across identities. A
resolved `database` replaces the `database+tenant` naming entirely, including for the default tenant, which resolves
as `Default`. A user name and password authenticate with SCRAM; an access token with `MONGODB-OIDC`, asking the
resolver again when the driver needs a fresh token.

## Observe a collection

```python
from cratis_arc import Observable


@query
async def observe_authors(authors: Collection[Author]) -> Observable[list[Author]]:
    return await authors.observe(sort="first_name")
```

The query result is pushed to the client again each time the collection changes in the tenant's database, over SSE,
WebSockets or either hub. `await authors.observe()` loads the first result right away, so an HTTP snapshot is served
at once; `return authors.observe()` (not awaited) starts on the first subscription. Paging and sorting the client asks
for apply to every result, in memory. A result equal to the last one is not sent again.

One database-level change stream is shared by every observer of a database. It reopens from its resume token after
a failure and tells the observers to run again, and it closes when the last observer leaves. Observation says that a
collection changed; the query decides what to send.

A server without change streams (not a replica set) fails observable queries with `ChangeStreamsNotSupported`. Set
`poll_interval` to re-run them on an interval instead; a warning is logged when that happens.

## Test

See [Testing](testing.md) for the in-process scenarios. `cratis_arc_mongodb.testing` has `mongodb_url()`, `is_available(url)`, `unique_database(prefix)` and
`drop_databases(mongodb, tenants)`:

```python
@pytest.fixture
async def mongodb():
    url = mongodb_url()
    if not url or not is_available(url):
        pytest.skip("No MongoDB")
    extension = MongoDB(url=url, database=unique_database("library"))
    yield extension
    await drop_databases(extension, tenants=["acme"])
    await extension.close()
```

The package's own integration tests are marked `mongodb` and run against `MONGODB_URL`; they are skipped when it is
unset or nothing answers.

## Keep Chronicle-backed read models read-only

A read model that a Chronicle projection or reducer builds is changed by appending events. A write through its
`Collection` bypasses the events that explain the state, and the next replay replaces it. Write only to models your
application owns.

`cratis_arc_mongodb.read_model_writes` is the check for this, rule `ARCCHR0041`. It reads your source without
importing it, so it needs no change in how you inject or use `Collection[T]`:

```bash
python -m cratis_arc_mongodb.read_model_writes src
```

```text
src/library/register_author.py:14:15: ARCCHR0041 'insert' writes to read model 'Author', which only its Chronicle projection or reducer may change. Append an event instead.
```

It exits with 1 when it finds a write, so a CI step or a pre-commit hook can run it as is. `--warn` reports the
findings and exits 0. Put `# noqa: ARCCHR0041` on any line of a call to accept it.

The check fails closed. A path that does not exist exits with 2, also with `--warn`, so a mistyped path in CI does not
pass silently. A file it cannot read or parse is named on stderr and fails the check unless `--warn` is given, because
its writes are unknown.

A class is Chronicle-backed when it is decorated with `read_model` from `cratis_chronicle`, or when it is the model of
a `@projection(Model)` or `@reducer(Model)` (also `read_model=Model`) in any scanned file; scan the projections and the
code that writes together. A write is a call of `insert`, `insert_many`, `upsert`, `replace`, `update`, `delete` or
`delete_many` on a `Collection[Model]` parameter, annotated variable or attribute of the same class (also
`Collection[Model] | None`), on `mongodb.collection(Model)` or on `through(overlay)` of one of them; and a driver write
such as `insert_one` or `bulk_write` on what `get()` returns for them, inline or bound to a name. A name follows its
latest binding in the source. Reads, and writes to models Chronicle does not back, are not reported.

It is a guardrail on statically visible calls, not a security boundary. Models are matched by class name across the
scanned files. It does not follow a collection passed through an untyped variable or helper, raw commands, a collection
named at runtime, or a client you build yourself. It is a command-line check, not a type checker plugin; it does not run
in your editor. The same rule exists for .NET
([ARCCHR0041](https://www.cratis.io/arc/backend/csharp/chronicle/code-analysis/arcchr0041/)) and TypeScript.

## Related

- [Queries](queries.md#paging-and-sorting) and [observable queries](observable-queries.md).
- [Tenancy](tenancy.md) for how the tenant is resolved.
- The [connection resolution contract](/arc/connection-resolution-contract/) shared by every Arc.
