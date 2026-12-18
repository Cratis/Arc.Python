# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The MongoDB extension of an Arc application."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, TypeVar, get_args, get_origin

from cratis_arc.context import is_default_tenant
from cratis_arc.services import Services

from .collection import Collection, Database, OverlaySource
from .connections import Connection, ConnectionResolution, Connections
from .naming import NamingPolicy, NamingPolicyName
from .naming import naming_policy as resolve_naming_policy
from .observation import DatabaseWatcher
from .overlay import LayerTombstoneLocator, TombstoneLocation, TombstoneLocator, chronicle_tombstones

if TYPE_CHECKING:
    from cratis_arc.application import Arc
    from cratis_arc.context import ArcContext
    from cratis_arc.rehearsals.overlays import ReadModelOverlay, ReadModelOverlayLayer

__all__ = ["DatabaseNameResolver", "MongoDB", "ServerResolver", "default_database_name"]

T = TypeVar("T")

DatabaseNameResolver = Callable[[str | None, "MongoDB"], str]
"""Names the database of a tenant (``None`` for the default tenant)."""

ServerResolver = Callable[["MongoDB"], str]
"""Chooses the connection string every connection starts from."""


def default_database_name(tenant: str | None, mongodb: MongoDB) -> str:
    """``database`` for the default tenant and ``database+tenant`` for a named one, as Arc on .NET and Chronicle do."""
    if is_default_tenant(tenant):
        return mongodb.database
    return f"{mongodb.database}+{tenant}"


def _configured_server(mongodb: MongoDB) -> str:
    return mongodb.url


class MongoDB:
    """Tenant-aware MongoDB for an Arc application.

    >>> arc.use(MongoDB(url="mongodb://localhost:27017/?replicaSet=rs0", database="library"))  # doctest: +SKIP

    Query functions, command handlers, ``provide`` and validators can then declare ``Collection[Author]``,
    ``Database``, ``MongoDB`` or ``AsyncMongoClient`` parameters. The tenant of the operation selects the database.

    Args:
        url: The connection string; defaults to ``MONGODB_URL``. Keep credentials out of source control.
        database: The database of the default tenant. A named tenant ``acme`` uses ``<database>+acme``.
        naming_policy: ``"camel_case"`` (default), ``"snake_case"``, ``"as_declared"`` or a
            :class:`~cratis_arc_mongodb.NamingPolicy`.
        direct_connection: Connect to the one server given instead of discovering the replica set; ``None`` lets the
            connection string decide.
        database_resolver: ``(tenant, mongodb) -> name``, replacing the ``database+tenant`` naming.
        server_resolver: ``(mongodb) -> connection string``, replacing ``url``.
        connection_resolution: Where to connect and as whom, per tenant
            (:class:`~cratis_arc_mongodb.ConnectionResolution`).
        max_pool_size: Connections per server and identity; the driver's default when ``None``.
        poll_interval: Seconds between re-runs of observable queries when the server has no change streams. ``None``
            (default) fails such queries with :class:`~cratis_arc_mongodb.ChangeStreamsNotSupported` instead.
        tombstones: ``(tenant, suffix, mongodb) -> TombstoneLocation | None``: where the layer's removals are recorded.
            The suffix is a string, the lowercased rehearsal name for a rehearsal alone.
        layer_tombstones: Like ``tombstones``, but receives the
            :class:`~cratis_arc.rehearsals.ReadModelOverlayLayer` instead of its suffix. Pass at most one locator;
            with neither, use :func:`chronicle_tombstones`.
        client_options: Further keyword arguments for ``pymongo.AsyncMongoClient``.
    """

    def __init__(
        self,
        url: str | None = None,
        database: str = "",
        *,
        naming_policy: NamingPolicyName | NamingPolicy | None = "camel_case",
        direct_connection: bool | None = None,
        database_resolver: DatabaseNameResolver | None = None,
        server_resolver: ServerResolver | None = None,
        connection_resolution: ConnectionResolution | None = None,
        max_pool_size: int | None = None,
        poll_interval: float | None = None,
        client_options: Mapping[str, Any] | None = None,
        tombstones: TombstoneLocator | None = None,
        layer_tombstones: LayerTombstoneLocator | None = None,
    ) -> None:
        resolved_url = url or os.environ.get("MONGODB_URL", "")
        if not resolved_url and server_resolver is None:
            raise ValueError("MongoDB needs a url (or the MONGODB_URL environment variable, or a server_resolver)")
        if not database:
            raise ValueError("MongoDB needs the database of the default tenant")
        if poll_interval is not None and poll_interval <= 0:
            raise ValueError("poll_interval must be greater than zero")
        self.url = resolved_url
        self.database = database
        self.policy = resolve_naming_policy(naming_policy)
        self.direct_connection = direct_connection
        self.database_resolver: DatabaseNameResolver = database_resolver or default_database_name
        self.server_resolver: ServerResolver = server_resolver or _configured_server
        self.connection_resolution = connection_resolution
        self.max_pool_size = max_pool_size
        self.poll_interval = poll_interval
        self.client_options = dict(client_options or {})
        self._configure_tombstones(tombstones, layer_tombstones)
        self.connections = Connections(self)
        self._watchers: dict[tuple[str, str], DatabaseWatcher] = {}

    # -- Arc ---------------------------------------------------------------------------------------------------

    def configure(self, arc: Arc) -> None:
        """Register the services and close the clients when the application stops."""
        arc.services.add_singleton(MongoDB, self)
        arc.services.add_resolver(self.resolve_service)
        arc.features["mongodb"] = self
        arc.on_shutdown(self.close)

    def resolve_service(self, annotation: Any, context: ArcContext) -> Any:
        """Resolve ``Collection[T]``, ``Database`` and ``AsyncMongoClient`` for the tenant of ``context``.

        Collections read through the overlay of the work at the time of each read
        (:func:`~cratis_arc.rehearsals.current_read_model_overlay`): in a rehearsal its read models on top of
        production's, in an entered branch the branch's."""
        from cratis_arc.rehearsals.overlays import current_read_model_overlay
        from pymongo import AsyncMongoClient

        tenant = context.tenant_id

        def overlay() -> ReadModelOverlay:
            return current_read_model_overlay(context)

        origin = get_origin(annotation)
        if origin is Collection:
            (document_type,) = get_args(annotation)
            return Collection(self, document_type, tenant, overlay=overlay)
        if annotation is Database:
            return Database(self, tenant, overlay=overlay)
        if annotation is AsyncMongoClient or origin is AsyncMongoClient:
            return self.connections.base_client()
        return Services.NOT_RESOLVED

    # -- access ------------------------------------------------------------------------------------------------

    def collection(
        self,
        document_type: type[T],
        tenant: str | None = None,
        *,
        name: str | None = None,
        rehearsal: str | None = None,
        overlay: OverlaySource | None = None,
    ) -> Collection[T]:
        """The typed collection of ``document_type`` for ``tenant``, outside a command or query (jobs, startup).

        With ``rehearsal``, reads see that rehearsal's read models on top of production's; with ``overlay`` they go
        through it, for example ``current_read_model_overlay`` to follow the current work.
        """
        return Collection(
            self, document_type, tenant, name=name, rehearsal=rehearsal.lower() if rehearsal else None, overlay=overlay
        )

    def database_for(
        self, tenant: str | None = None, *, rehearsal: str | None = None, overlay: OverlaySource | None = None
    ) -> Database:
        """The database of ``tenant``; with ``rehearsal`` or ``overlay``, its collections read through it."""
        return Database(self, tenant, rehearsal=rehearsal.lower() if rehearsal else None, overlay=overlay)

    def _configure_tombstones(
        self, tombstones: TombstoneLocator | None, layer_tombstones: LayerTombstoneLocator | None
    ) -> None:
        if tombstones is not None and layer_tombstones is not None:
            raise ValueError("Pass only one of tombstones and layer_tombstones")
        self.tombstones = tombstones
        self.layer_tombstones = layer_tombstones

    def _locate_tombstones(self, tenant: str | None, layer: ReadModelOverlayLayer) -> TombstoneLocation | None:
        if self.layer_tombstones is not None:
            return self.layer_tombstones(tenant, layer, self)
        if self.tombstones is not None:
            return self.tombstones(tenant, layer.suffix, self)
        return chronicle_tombstones(tenant, layer, self)

    def watcher(self, connection: Connection) -> DatabaseWatcher:
        """The shared change stream of a connection's database."""
        key = (connection.key, connection.database)
        watcher = self._watchers.get(key)
        if watcher is None:
            watcher = DatabaseWatcher(
                connection.client[connection.database],
                poll_interval=self.poll_interval,
                on_idle=lambda idle: self._forget(key, idle),
            )
            self._watchers[key] = watcher
        return watcher

    def _forget(self, key: tuple[str, str], watcher: DatabaseWatcher) -> None:
        if self._watchers.get(key) is watcher:
            del self._watchers[key]

    async def close(self) -> None:
        """Close the change streams and the clients."""
        watchers = list(self._watchers.values())
        self._watchers.clear()
        for watcher in watchers:
            await watcher.close()
        await self.connections.close()
