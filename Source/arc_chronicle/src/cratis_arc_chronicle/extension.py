# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The Chronicle extension: connects a ``ChronicleClient`` with the application and plugs it into the pipelines.

>>> arc = Arc("Library", packages=["library"])                                     # doctest: +SKIP
>>> arc.use(Chronicle("chronicle://localhost:35000", event_store="library"))       # doctest: +SKIP

On startup the client connects and the event store of the default namespace is created, with the event types,
reactors, reducers, projections and constraints of the application's packages registered (reactors and reducers start
observing). Each tenant's namespace is created, and registered the same way, the first time the tenant uses it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Protocol

from cratis_arc import ArcContext, CommandResult, Services
from cratis_arc.context import is_default_tenant
from cratis_arc.event_model.contributions import add_contributor
from cratis_arc.responses import CommandContext
from cratis_arc.services import UnresolvedDependencyError
from cratis_chronicle import DEFAULT_NAMESPACE, Artifacts, ChronicleClient, ChronicleConnectionOptions, ChronicleError

from .appending import EventsResponseHandler
from .auditing import AUDIT_EVENT_TYPES, ChronicleAudit
from .event_model import contributor
from .resolution import resolve

if TYPE_CHECKING:
    from cratis_arc import Arc
    from cratis_chronicle import EventStore

__all__ = ["Chronicle", "ClientEventStores", "EventStoreProvider", "artifacts_of"]

logger = logging.getLogger("cratis_arc_chronicle")

COMMAND_CONTEXT_ITEM = "cratis_arc_chronicle.command"
"""Where the command being executed is kept in ``ArcContext.items``, for read model injection."""


class EventStoreProvider(Protocol):
    """Gives the event store of a namespace. :class:`ClientEventStores` over a client, or a fake in tests."""

    async def get(self, namespace: str) -> EventStore: ...

    async def close(self) -> None: ...


class ClientEventStores:
    """The event stores of one event store name, through a connected :class:`~cratis_chronicle.ChronicleClient`."""

    def __init__(self, client: ChronicleClient, event_store: str) -> None:
        self.client = client
        self.event_store = event_store

    async def get(self, namespace: str) -> EventStore:
        return await self.client.get_event_store(self.event_store, namespace)

    async def close(self) -> None:
        await self.client.close()


def _within(module: str, packages: Sequence[str]) -> bool:
    return not packages or any(module == p or module.startswith(p + ".") for p in packages)


def artifacts_of(
    packages: Sequence[str], services: Services | None = None, arc: Arc | None = None, *, audit_events: bool = False
) -> Artifacts:
    """The Chronicle artifacts declared in ``packages`` (every imported one when empty).

    Reactors, reducers, projections and constraints registered in ``arc.services`` are resolved from it, so they can
    take services; any other is created without arguments. ``audit_events`` adds the event types of the audited
    actions (:mod:`cratis_arc_chronicle.auditing`).
    """
    everything = Artifacts.discover(*packages)

    def kept(classes: Sequence[type]) -> tuple[type, ...]:
        return tuple(c for c in classes if _within(c.__module__, packages))

    def create(cls: type) -> object:
        if arc is not None and services is not None and services.is_registered(cls):
            return services.resolve(cls, arc.context())
        return cls()

    event_types = kept(everything.event_types)
    if audit_events:
        event_types += tuple(t for t in AUDIT_EVENT_TYPES.values() if t not in event_types)
    return Artifacts(
        event_types=event_types,
        reactors=kept(everything.reactors),
        reducers=kept(everything.reducers),
        projections=kept(everything.projections),
        constraints=kept(everything.constraints),
        instance_factory=create,
    )


class Chronicle:
    """Connects an Arc application to a Chronicle event store.

    Args:
        connection_string: The kernel to connect to, ``chronicle://host:port`` (see the Chronicle client's connection
            strings), or parsed options.
        event_store: The event store name; defaults to the application name.
        packages: Packages whose Chronicle artifacts are registered; defaults to the application's packages.
        namespace_for_tenant: Maps a tenant id to a namespace. The default maps the default tenant to Chronicle's
            default namespace and any other tenant to a namespace of the same name.
        event_stores: Use these event stores instead of connecting a client, for example
            :class:`~cratis_arc_chronicle.testing.FakeEventStores` in tests.
        connect_timeout: Seconds to wait for the kernel on startup.
        audit: Append an event for every audited action (rehearsal selections, overrides use) to the event log of
            the tenant's production namespace, on top of the application's audit.
    """

    def __init__(
        self,
        connection_string: str | ChronicleConnectionOptions = "chronicle://localhost:35000",
        event_store: str | None = None,
        *,
        packages: Sequence[str] | None = None,
        namespace_for_tenant: Callable[[str], str] | None = None,
        event_stores: EventStoreProvider | None = None,
        connect_timeout: float = 30.0,
        audit: bool = True,
    ) -> None:
        self.connection_string = connection_string
        self.event_store = event_store
        self.packages = list(packages) if packages is not None else None
        self.namespace_for_tenant = namespace_for_tenant or default_namespace_for_tenant
        self.event_stores = event_stores
        self.connect_timeout = connect_timeout
        self.audit = audit
        self.arc: Arc | None = None

    def configure(self, arc: Arc) -> None:
        self.arc = arc
        if self.event_store is None:
            self.event_store = arc.name
        arc.features["chronicle"] = self
        arc.add_response_handler(EventsResponseHandler(self))
        arc.add_command_filter(self._remember_command)
        arc.services.add_resolver(lambda annotation, context: resolve(self, annotation, context))
        add_contributor(arc, contributor(self.packages))
        arc.on_startup(self.start)
        arc.on_shutdown(self.stop)
        if self.audit:
            arc.use_audit(ChronicleAudit(arc.audit, self))

    @property
    def client(self) -> ChronicleClient | None:
        """The connected client, when the extension connected one."""
        return self.event_stores.client if isinstance(self.event_stores, ClientEventStores) else None

    async def start(self) -> None:
        """Connect to the kernel and register the artifacts in the default namespace. Called on application startup."""
        if self.event_stores is None:
            assert self.arc is not None and self.event_store is not None
            self.arc.build()
            packages = self.packages if self.packages is not None else self.arc.packages
            client = ChronicleClient(
                self.connection_string,
                artifacts=artifacts_of(packages, self.arc.services, self.arc, audit_events=self.audit),
                registrant=self.arc.name,
                connect_timeout=self.connect_timeout,
            )
            await client.connect()
            self.event_stores = ClientEventStores(client, self.event_store)
        await self.event_stores.get(DEFAULT_NAMESPACE)

    async def stop(self) -> None:
        """Stop the reactors and reducers and close the connection. Called on application shutdown."""
        if self.event_stores is not None:
            await self.event_stores.close()
            if isinstance(self.event_stores, ClientEventStores):
                self.event_stores = None

    def namespace_of(self, context: ArcContext) -> str:
        """The namespace of the tenant ``context`` runs for."""
        return self.namespace_for_tenant(context.tenant_id)

    async def event_store_for(self, context: ArcContext) -> EventStore:
        """The event store of the tenant's namespace.

        Raises:
            UnresolvedDependencyError: Chronicle is not started, or the kernel cannot be reached.
        """
        if self.event_stores is None:
            raise UnresolvedDependencyError(ChronicleClient, "Chronicle is not started")
        try:
            return await self.event_stores.get(self.namespace_of(context))
        except ChronicleError as error:
            logger.warning("Chronicle is unavailable: %s", error)
            raise UnresolvedDependencyError(ChronicleClient) from error

    async def _remember_command(self, command_context: CommandContext) -> CommandResult | None:
        command_context.context.items[COMMAND_CONTEXT_ITEM] = command_context
        return None


def default_namespace_for_tenant(tenant_id: str) -> str:
    """The default tenant uses Chronicle's default namespace; any other tenant a namespace of its own name."""
    return DEFAULT_NAMESPACE if is_default_tenant(tenant_id) else tenant_id


def current_command(context: ArcContext) -> CommandContext | None:
    """The command ``context`` is executing, when it executes one."""
    value: Any = context.items.get(COMMAND_CONTEXT_ITEM)
    return value if isinstance(value, CommandContext) else None
