# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Typed, tenant-scoped collections and databases.

Declare them as parameters of a query, a command handler, ``provide`` or a validator; the tenant of the operation
picks the database::

    @query
    async def all_authors(authors: Collection[Author]) -> list[Author]:
        return await authors.find(sort="name")

In a rehearsal or a branch, every read sees its read models on top of production's (:mod:`.overlay`); writes go to
production's collection.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from cratis_arc.context import QueryContext
from cratis_arc.rehearsals.overlays import ReadModelOverlay
from cratis_arc.results import SortDirection
from pymongo.errors import OperationFailure

from .codec import (
    SortSpec,
    collection_name,
    from_document,
    stored_path,
    to_bson,
    to_document,
    translate_filter,
    translate_sort,
    translate_update,
)
from .connections import Connection, Purpose
from .observation import ChangeStreamObservable, DatabaseWatcher
from .overlay import TombstoneLayer, overlay_ids, overlay_stages

if TYPE_CHECKING:
    from pymongo.asynchronous.collection import AsyncCollection
    from pymongo.asynchronous.database import AsyncDatabase

    from .extension import MongoDB

__all__ = ["Collection", "Database", "MongoQuery", "OverlaySource"]

T = TypeVar("T")

OverlaySource = ReadModelOverlay | Callable[[], ReadModelOverlay]
"""The overlay reads go through: a fixed one, or one resolved for every read (the current work's)."""


def _overlay_source(rehearsal: str | None, overlay: OverlaySource | None) -> OverlaySource | None:
    if overlay is not None:
        return overlay
    return ReadModelOverlay.for_rehearsal(rehearsal) if rehearsal else None


_AUTHENTICATION_FAILED = 18


class Database:
    """The database of a tenant. Resolve it by declaring a parameter annotated ``Database``.

    Its collections read through ``overlay``, or the rehearsal ``rehearsal``; production when neither is given.
    """

    def __init__(
        self,
        mongodb: MongoDB,
        tenant: str | None,
        purpose: Purpose = "runtime",
        *,
        rehearsal: str | None = None,
        overlay: OverlaySource | None = None,
    ) -> None:
        self.mongodb = mongodb
        self.tenant = tenant
        self.purpose = purpose
        self.rehearsal = rehearsal
        self._overlay = _overlay_source(rehearsal, overlay)

    async def get(self) -> AsyncDatabase[Any]:
        """The driver's database, for what the typed collections do not cover."""
        connection = await self.mongodb.connections.connect(self.tenant, self.purpose)
        return connection.client[connection.database]

    async def name(self) -> str:
        """The name of the tenant's database."""
        return (await self.get()).name

    def collection(self, document_type: type[T], name: str | None = None) -> Collection[T]:
        """The typed collection of ``document_type`` in this database."""
        return Collection(
            self.mongodb, document_type, self.tenant, name=name, purpose=self.purpose, overlay=self._overlay
        )


class Collection(Generic[T]):
    """A typed collection in the database of a tenant.

    Documents are Pydantic models or dataclasses; they are stored with the naming policy (``camelCase`` by default)
    and the id field as ``_id``. Filters and sorts are written with Python (or wire) field names and Python values:
    ``await authors.find({"born": {"$gt": date(1900, 1, 1)}}, sort="-born")``.

    Reads go through ``overlay``: a :class:`~cratis_arc.rehearsals.ReadModelOverlay`, or a function giving the
    overlay of every read, such as :func:`~cratis_arc.rehearsals.current_read_model_overlay`. ``rehearsal`` is short
    for the overlay of that rehearsal. In a rehearsal or a branch, every read sees its read models on top of
    production's; writes go to production's collection.
    """

    def __init__(
        self,
        mongodb: MongoDB,
        document_type: type[T],
        tenant: str | None,
        *,
        name: str | None = None,
        purpose: Purpose = "runtime",
        rehearsal: str | None = None,
        overlay: OverlaySource | None = None,
    ) -> None:
        self.mongodb = mongodb
        self.document_type = document_type
        self.tenant = tenant
        self.purpose = purpose
        self.name = name or collection_name(document_type, mongodb.policy)
        self._overlay = _overlay_source(rehearsal, overlay)

    @property
    def overlay(self) -> ReadModelOverlay | None:
        """The overlay the next read goes through, or ``None`` when it reads production only."""
        source = self._overlay
        overlay = source() if callable(source) else source
        return None if overlay is None or overlay.is_production else overlay

    def through(self, overlay: ReadModelOverlay | None) -> Collection[T]:
        """This collection read through ``overlay``, whatever the work runs in; ``None`` reads production."""
        return Collection(
            self.mongodb,
            self.document_type,
            self.tenant,
            name=self.name,
            purpose=self.purpose,
            overlay=overlay or ReadModelOverlay(),
        )

    # -- the driver --------------------------------------------------------------------------------------------

    async def get(self) -> AsyncCollection[Any]:
        """The driver's collection, for what this wrapper does not cover."""
        connection = await self.mongodb.connections.connect(self.tenant, self.purpose)
        return connection.client[connection.database][self.name]

    async def _run(self, operation: Callable[[AsyncCollection[Any]], Any]) -> Any:
        collection = await self.get()
        try:
            return await operation(collection)
        except OperationFailure as error:
            if error.code == _AUTHENTICATION_FAILED:
                # Credentials may have been rotated: resolve again on the next attempt.
                self.mongodb.connections.invalidate(self.tenant, self.purpose)
            raise

    # -- conversions -------------------------------------------------------------------------------------------

    def filter(self, query: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The stored form of a filter written with Python field names and values."""
        return translate_filter(self.document_type, query, self.mongodb.policy)

    def sort(self, sort: SortSpec | None) -> list[tuple[str, int]]:
        """The stored form of a sort."""
        return translate_sort(self.document_type, sort, self.mongodb.policy)

    def _id_filter(self, id: Any) -> dict[str, Any]:  # noqa: A002
        return {"_id": to_bson(id, self.mongodb.policy)}

    def _read(self, stored: Mapping[str, Any]) -> T:
        return from_document(self.document_type, stored, self.mongodb.policy)

    def _write(self, document: T) -> dict[str, Any]:
        if not isinstance(document, self.document_type):
            raise TypeError(f"Expected a '{self.document_type.__name__}', got '{type(document).__name__}'")
        return to_document(document, self.mongodb.policy)

    def _write_with_id(self, document: T) -> dict[str, Any]:
        stored = self._write(document)
        if stored.get("_id") is None:
            raise ValueError(f"A '{self.document_type.__name__}' needs a value in its id field to be replaced")
        return stored

    # -- the overlay -------------------------------------------------------------------------------------------

    async def _removed(self, connection: Connection, overlay: ReadModelOverlay) -> list[list[Any]]:
        """The ``_id`` values each layer of ``overlay`` removed, read from Chronicle's tombstones."""
        removed: list[list[Any]] = []
        for layer in overlay.layers:
            location = self.mongodb.tombstones(self.tenant, TombstoneLayer.of(layer), self.mongodb)
            if location is None:
                removed.append([])
                continue
            tombstones = connection.client[location.database][location.collection]
            query = {"suffix": layer.suffix, "container": self.name}
            keys = [
                stored["key"]
                async for stored in tombstones.find(query, {"key": 1, "_id": 0})
                if isinstance(stored.get("key"), str)
            ]
            removed.append(overlay_ids(self.document_type, keys, self.mongodb.policy))
        return removed

    async def _aggregate(self, overlay: ReadModelOverlay, stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Run ``stages`` on the collection as ``overlay`` sees it."""
        connection = await self.mongodb.connections.connect(self.tenant, self.purpose)
        removed = await self._removed(connection, overlay)
        pipeline = [*overlay_stages(self.name, overlay, removed), *stages]

        async def run(collection: AsyncCollection[Any]) -> list[dict[str, Any]]:
            cursor = await collection.aggregate(pipeline)
            return [stored async for stored in cursor]

        return await self._run(run)  # type: ignore[no-any-return]

    @staticmethod
    def _window(
        stored_filter: dict[str, Any], sort: list[tuple[str, int]], skip: int = 0, limit: int = 0
    ) -> list[dict[str, Any]]:
        stages: list[dict[str, Any]] = []
        if stored_filter:
            stages.append({"$match": stored_filter})
        if sort:
            stages.append({"$sort": dict(sort)})
        if skip:
            stages.append({"$skip": skip})
        if limit:
            stages.append({"$limit": limit})
        return stages

    # -- reading -----------------------------------------------------------------------------------------------

    async def find(
        self,
        query: Mapping[str, Any] | None = None,
        *,
        sort: SortSpec | None = None,
        skip: int = 0,
        limit: int = 0,
    ) -> list[T]:
        """The documents matching ``query``."""
        overlay = self.overlay
        if overlay is not None:
            stages = self._window(self.filter(query), self.sort(sort), skip, limit)
            return [self._read(stored) for stored in await self._aggregate(overlay, stages)]

        async def run(collection: AsyncCollection[Any]) -> list[T]:
            cursor = collection.find(self.filter(query), sort=self.sort(sort) or None, skip=skip, limit=limit)
            return [self._read(stored) async for stored in cursor]

        return await self._run(run)  # type: ignore[no-any-return]

    async def find_one(self, query: Mapping[str, Any] | None = None, *, sort: SortSpec | None = None) -> T | None:
        """The first document matching ``query``, or ``None``."""
        overlay = self.overlay
        if overlay is not None:
            found = await self._aggregate(overlay, self._window(self.filter(query), self.sort(sort), 0, 1))
            return self._read(found[0]) if found else None

        async def run(collection: AsyncCollection[Any]) -> T | None:
            stored = await collection.find_one(self.filter(query), sort=self.sort(sort) or None)
            return None if stored is None else self._read(stored)

        return await self._run(run)  # type: ignore[no-any-return]

    async def find_by_id(self, id: Any) -> T | None:  # noqa: A002
        """The document with ``id``, or ``None``."""
        overlay = self.overlay
        if overlay is not None:
            found = await self._aggregate(overlay, [{"$match": self._id_filter(id)}])
            return self._read(found[0]) if found else None

        async def run(collection: AsyncCollection[Any]) -> T | None:
            stored = await collection.find_one(self._id_filter(id))
            return None if stored is None else self._read(stored)

        return await self._run(run)  # type: ignore[no-any-return]

    async def count(self, query: Mapping[str, Any] | None = None) -> int:
        """The number of documents matching ``query``."""
        overlay = self.overlay
        if overlay is not None:
            counted = await self._aggregate(overlay, [*self._window(self.filter(query), []), {"$count": "count"}])
            return int(counted[0]["count"]) if counted else 0
        return await self._run(lambda c: c.count_documents(self.filter(query)))  # type: ignore[no-any-return]

    def query(self, query: Mapping[str, Any] | None = None, *, sort: SortSpec | None = None) -> MongoQuery[T]:
        """A query result that pages and sorts in MongoDB, from what the client asked for.

        Return it from a query: ``return authors.query({"active": True}, sort="name")``.
        """
        return MongoQuery(self, query, sort)

    # -- writing -----------------------------------------------------------------------------------------------

    async def insert(self, document: T) -> None:
        """Insert a document. Raises ``pymongo.errors.DuplicateKeyError`` when its id (or a unique index) is taken."""
        stored = self._write(document)
        await self._run(lambda c: c.insert_one(stored))

    async def insert_many(self, documents: Iterable[T]) -> None:
        """Insert documents, in order."""
        stored = [self._write(d) for d in documents]
        if stored:
            await self._run(lambda c: c.insert_many(stored))

    async def upsert(self, document: T) -> None:
        """Replace the document with the same id, or insert it."""
        stored = self._write_with_id(document)
        await self._run(lambda c: c.replace_one({"_id": stored["_id"]}, stored, upsert=True))

    async def replace(self, document: T) -> bool:
        """Replace the document with the same id. Returns whether one was there."""
        stored = self._write_with_id(document)
        result = await self._run(lambda c: c.replace_one({"_id": stored["_id"]}, stored))
        return bool(result.matched_count)

    async def update(self, id: Any, update: Mapping[str, Any]) -> bool:  # noqa: A002
        """Apply update operators to the document with ``id``: ``{"$set": {"name": "Ada"}}``. Returns whether one
        was there."""
        stored = translate_update(self.document_type, update, self.mongodb.policy)
        result = await self._run(lambda c: c.update_one(self._id_filter(id), stored))
        return bool(result.matched_count)

    async def delete(self, id: Any) -> bool:  # noqa: A002
        """Delete the document with ``id``. Returns whether one was there."""
        result = await self._run(lambda c: c.delete_one(self._id_filter(id)))
        return bool(result.deleted_count)

    async def delete_many(self, query: Mapping[str, Any] | None = None) -> int:
        """Delete the documents matching ``query``. Returns how many."""
        result = await self._run(lambda c: c.delete_many(self.filter(query)))
        return int(result.deleted_count)

    async def create_index(self, *fields: str | tuple[str, Any], unique: bool = False, name: str | None = None) -> str:
        """Create an index over fields given by Python name (``"-born"`` descends). Uses the ``schema`` purpose, so a
        connection resolver can hand out a more privileged identity."""
        keys = self.sort(list(fields))
        schema = Collection(self.mongodb, self.document_type, self.tenant, name=self.name, purpose="schema")
        options: dict[str, Any] = {"unique": unique}
        if name:
            options["name"] = name
        return await schema._run(lambda c: c.create_index(keys, **options))  # type: ignore[no-any-return]

    # -- observing ---------------------------------------------------------------------------------------------

    def observe(
        self, query: Mapping[str, Any] | None = None, *, sort: SortSpec | None = None
    ) -> ChangeStreamObservable[list[T]]:
        """The documents matching ``query``, again each time the collection changes.

        Return it from an observable query. ``return await authors.observe()`` loads the first result right away,
        so an HTTP snapshot is served at once; ``return authors.observe()`` starts on the first subscription.
        Paging and sorting the client asks for apply to every result. It reads through the overlay of the work that
        observes, for as long as it is observed.
        """
        pinned = self.through(self.overlay)

        async def load() -> list[T]:
            return await pinned.find(query, sort=sort)

        return ChangeStreamObservable(load, pinned._watcher)

    def observe_one(self, query: Mapping[str, Any] | None = None) -> ChangeStreamObservable[T | None]:
        """The first document matching ``query`` (or ``None``), again each time the collection changes."""
        pinned = self.through(self.overlay)
        return ChangeStreamObservable(lambda: pinned.find_one(query), pinned._watcher)

    def observe_by_id(self, id: Any) -> ChangeStreamObservable[T | None]:  # noqa: A002
        """The document with ``id`` (or ``None``), again each time the collection changes."""
        pinned = self.through(self.overlay)
        return ChangeStreamObservable(lambda: pinned.find_by_id(id), pinned._watcher)

    async def _watcher(self) -> list[tuple[DatabaseWatcher, str]]:
        """What to watch: the collection; in a rehearsal or a branch also the collection and the tombstones of each
        layer of its overlay."""
        connection = await self.mongodb.connections.connect(self.tenant, self.purpose)
        watcher = self.mongodb.watcher(connection)
        overlay = self.overlay
        if overlay is None:
            return [(watcher, self.name)]
        watched = [(watcher, self.name)]
        for index, layer in enumerate(overlay.layers):
            watched.append((watcher, overlay.apply(self.name, index)))
            location = self.mongodb.tombstones(self.tenant, TombstoneLayer.of(layer), self.mongodb)
            if location is not None:
                tombstones = Connection(client=connection.client, database=location.database, key=connection.key)
                watched.append((self.mongodb.watcher(tombstones), location.collection))
        return watched


class MongoQuery(Generic[T]):
    """A query result paged and sorted in MongoDB with the paging and sorting of the query context.

    The client's sort field is the wire (camelCase) name of a field; it sorts before the query's own ``sort``.
    """

    def __init__(self, collection: Collection[T], query: Mapping[str, Any] | None, sort: SortSpec | None) -> None:
        self.collection = collection
        self.query = query
        self.sort = sort

    async def page(self, context: QueryContext | None) -> tuple[list[T], int]:
        """The requested page and the total number of matching documents."""
        context = context or QueryContext()
        collection = self.collection
        sort = collection.sort(self.sort)
        if context.sorting.is_sorted:
            field = stored_path(collection.document_type, context.sorting.field, collection.mongodb.policy)
            direction = -1 if context.sorting.direction == SortDirection.DESCENDING else 1
            sort = [(field, direction)] + [entry for entry in sort if entry[0] != field]
        if not any(entry[0] == "_id" for entry in sort) and sort:
            sort.append(("_id", 1))  # a stable order across pages
        paged = context.paging.is_paged
        skip = context.paging.skip if paged else 0
        limit = context.paging.page_size if paged else 0
        stored_filter = collection.filter(self.query)
        overlay = collection.overlay
        if overlay is not None:
            counted = await collection._aggregate(
                overlay, [*collection._window(stored_filter, []), {"$count": "count"}]
            )
            found = await collection._aggregate(overlay, collection._window(stored_filter, sort, skip, limit))
            return [collection._read(stored) for stored in found], int(counted[0]["count"]) if counted else 0

        async def run(raw: AsyncCollection[Any]) -> tuple[list[T], int]:
            total = await raw.count_documents(stored_filter)
            cursor = raw.find(stored_filter, sort=sort or None, skip=skip, limit=limit)
            return [collection._read(stored) async for stored in cursor], total

        return await collection._run(run)  # type: ignore[no-any-return]

    async def to_list(self) -> list[T]:
        """Every matching document, unpaged."""
        return await self.collection.find(self.query, sort=self.sort)
