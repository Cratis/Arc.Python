# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The Chronicle extension: connects a ``ChronicleClient`` with the application and plugs it into the pipelines.

>>> arc = Arc("Library", packages=["library"])                                     # doctest: +SKIP
>>> arc.use(Chronicle("chronicle://localhost:35000", event_store="library"))       # doctest: +SKIP

On startup the client connects and the event store of the default namespace is created, with the event types,
reactors, reducers, projections and constraints of the application's packages registered (reactors and reducers start
observing). Each tenant's namespace is created, and registered the same way, the first time the tenant uses it.

Work in a rehearsal uses the rehearsal's event store, ``{namespace}~{rehearsal}``: what a command appends lands there,
never in production's. Every declared rehearsal is registered with Chronicle, with its merge setting, in the default
namespace on startup and in any other the first time work runs in it. The reactors of a rehearsal's event store run
in the rehearsal, so they resolve its configuration and services.

Work entered in a branch (:class:`~cratis_arc_chronicle.Branches`) uses the branch's event store.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Protocol

from cratis_arc import ArcContext, Services
from cratis_arc.context import is_default_tenant
from cratis_arc.event_model.contributions import add_contributor
from cratis_arc.rehearsals import PRODUCTION, Rehearsal, RehearsalContext, RehearsalTrust
from cratis_arc.rehearsals.resolution import detached_context, rehearsal_of
from cratis_arc.responses import CommandContext
from cratis_arc.services import UnresolvedDependencyError
from cratis_chronicle import DEFAULT_NAMESPACE, Artifacts, ChronicleClient, ChronicleConnectionOptions, ChronicleError
from cratis_chronicle.branches import rehearsal_namespace

from .appending import EventsResponseHandler
from .auditing import AUDIT_EVENT_TYPES, ChronicleAudit
from .branches import BranchOfAnotherNamespace, EnteredBranch, branch_context, entered_branch
from .event_model import contributor
from .resolution import resolve

if TYPE_CHECKING:
    from cratis_arc import Arc
    from cratis_chronicle import EventStore

__all__ = ["Chronicle", "ClientEventStores", "EventStoreProvider", "artifacts_of"]

try:
    from cratis_arc.context import current_command_context as _current_command_context
except ImportError:  # pragma: no cover - a cratis-arc from before command scopes
    _current_command_context = None  # type: ignore[assignment]

_LEGACY_COMMAND_ITEM = "cratis_arc_chronicle.command"
"""Where the command is kept in ``ArcContext.items`` when cratis-arc has no command scope (an older release)."""

logger = logging.getLogger("cratis_arc_chronicle")


class EventStoreProvider(Protocol):
    """Gives the event store of a namespace, a rehearsal's (``{namespace}~{rehearsal}``) included.
    :class:`ClientEventStores` over a client, or a fake in tests."""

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
        self._registrations: dict[tuple[str, str], asyncio.Future[None]] = {}

    def configure(self, arc: Arc) -> None:
        self.arc = arc
        if self.event_store is None:
            self.event_store = arc.name
        arc.features["chronicle"] = self
        arc.add_response_handler(EventsResponseHandler(self))
        if _current_command_context is None:  # pragma: no cover - an older cratis-arc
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
        await self._open(DEFAULT_NAMESPACE, PRODUCTION)
        await self._start_rehearsals(DEFAULT_NAMESPACE)

    async def stop(self) -> None:
        """Stop the reactors and reducers and close the connection. Called on application shutdown."""
        self._registrations.clear()
        if self.event_stores is not None:
            await self.event_stores.close()
            if isinstance(self.event_stores, ClientEventStores):
                self.event_stores = None

    async def _start_rehearsals(self, namespace: str) -> None:
        """Register every declared rehearsal in ``namespace`` and open its event store, so its reactors and
        projections pick up where they left off without waiting for a request. A failure is logged."""
        assert self.arc is not None
        for rehearsal in self.arc.rehearsals:
            await self.ensure_registered(namespace, rehearsal)
            try:
                await self._open(rehearsal_namespace(namespace, rehearsal.name), self._scope(rehearsal))
            except Exception as error:  # noqa: BLE001 - the rehearsal is opened again on its first use
                logger.warning(
                    "The event store of the rehearsal '%s' in '%s' could not be opened: %s",
                    rehearsal.name,
                    namespace,
                    error,
                )

    async def ensure_registered(self, namespace: str, rehearsal: Rehearsal) -> None:
        """Register ``rehearsal`` with Chronicle in the production ``namespace``, with its merge setting, once.

        A failure is logged and never raised: the next use tries again, and Chronicle registers a rehearsal it does
        not know, with merging off, on its first append.
        """
        key = (namespace, rehearsal.physical_name)
        registration = self._registrations.get(key)
        if registration is None:
            registration = asyncio.ensure_future(self._register(namespace, rehearsal))
            self._registrations[key] = registration
        try:
            await asyncio.shield(registration)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001
            if self._registrations.get(key) is registration:
                del self._registrations[key]
            logger.warning(
                "The rehearsal '%s' could not be registered with Chronicle in '%s': %s",
                rehearsal.name,
                namespace,
                error,
            )

    async def _register(self, namespace: str, rehearsal: Rehearsal) -> None:
        store = await self._open(namespace, PRODUCTION)
        await store.branches.register_rehearsal(rehearsal.name, allow_merge=rehearsal.allow_merge)
        logger.info(
            "Registered the rehearsal '%s' with Chronicle in '%s' (merge %s)",
            rehearsal.name,
            namespace,
            "allowed" if rehearsal.allow_merge else "off",
        )

    def _scope(self, rehearsal: Rehearsal) -> RehearsalContext:
        return RehearsalContext(rehearsal, trust=RehearsalTrust.SCOPE)

    async def _open(self, namespace: str, scope: RehearsalContext) -> EventStore:
        """Open the event store of ``namespace`` detached from the current operation, in ``scope``.

        Opening an event store the first time starts its reactors and reducers. They run in the context they are
        started in, so it is the rehearsal the event store belongs to, never the request that happened to open it.
        """
        assert self.event_stores is not None
        return await asyncio.create_task(self.event_stores.get(namespace), context=detached_context(scope))

    async def open_production(self, namespace: str) -> EventStore:
        """The event store of the production ``namespace``.

        Raises:
            UnresolvedDependencyError: Chronicle is not started, or the kernel cannot be reached.
        """
        if self.event_stores is None:
            raise UnresolvedDependencyError(ChronicleClient, "Chronicle is not started")
        try:
            return await self._open(namespace, PRODUCTION)
        except ChronicleError as error:
            logger.warning("Chronicle is unavailable: %s", error)
            raise UnresolvedDependencyError(ChronicleClient) from error

    async def open_branch(self, entered: EnteredBranch) -> EventStore:
        """The event store of the branch ``entered``, opened detached from the current operation: its reactors run in
        the branch's origin with the branch entered.

        Raises:
            UnresolvedDependencyError: Chronicle is not started, or the kernel cannot be reached.
        """
        if self.event_stores is None:
            raise UnresolvedDependencyError(ChronicleClient, "Chronicle is not started")
        try:
            return await asyncio.create_task(entered.branch.get_event_store(), context=branch_context(entered))
        except ChronicleError as error:
            logger.warning("Chronicle is unavailable: %s", error)
            raise UnresolvedDependencyError(ChronicleClient) from error

    def _entered_branch_of(self, context: ArcContext) -> EnteredBranch | None:
        entered = entered_branch()
        if entered is None:
            return None
        namespace = self.namespace_of(context)
        if entered.branch.namespace.split("~", 1)[0] != namespace:
            raise BranchOfAnotherNamespace(entered.branch.name, namespace)
        return entered

    def namespace_of(self, context: ArcContext) -> str:
        """The namespace of the tenant ``context`` runs for."""
        return self.namespace_for_tenant(context.tenant_id)

    def event_store_namespace_of(self, context: ArcContext) -> str:
        """The namespace of the event store ``context`` works with: the tenant's, in a rehearsal the rehearsal's,
        ``{namespace}~{rehearsal}``, and in an entered branch the branch's."""
        entered = self._entered_branch_of(context)
        if entered is not None:
            return entered.branch.namespace
        namespace = self.namespace_of(context)
        rehearsal = rehearsal_of(context).rehearsal
        return namespace if rehearsal is None else rehearsal_namespace(namespace, rehearsal.name)

    async def event_store_for(self, context: ArcContext) -> EventStore:
        """The event store of the tenant's namespace, in a rehearsal the rehearsal's event store, and in an entered
        branch the branch's.

        Raises:
            UnresolvedDependencyError: Chronicle is not started, or the kernel cannot be reached.
            BranchOfAnotherNamespace: The entered branch is not a branch of the tenant's namespace.
        """
        if self.event_stores is None:
            raise UnresolvedDependencyError(ChronicleClient, "Chronicle is not started")
        entered = self._entered_branch_of(context)
        if entered is not None:
            return await self.open_branch(entered)
        namespace = self.namespace_of(context)
        rehearsal = rehearsal_of(context).rehearsal
        try:
            if rehearsal is None:
                return await self._open(namespace, PRODUCTION)
            await self.ensure_registered(namespace, rehearsal)
            return await self._open(rehearsal_namespace(namespace, rehearsal.name), self._scope(rehearsal))
        except ChronicleError as error:
            logger.warning("Chronicle is unavailable: %s", error)
            raise UnresolvedDependencyError(ChronicleClient) from error

    async def _remember_command(self, command_context: CommandContext) -> None:  # pragma: no cover - older cratis-arc
        command_context.context.items[_LEGACY_COMMAND_ITEM] = command_context


def default_namespace_for_tenant(tenant_id: str) -> str:
    """The default tenant uses Chronicle's default namespace; any other tenant a namespace of its own name."""
    return DEFAULT_NAMESPACE if is_default_tenant(tenant_id) else tenant_id


def current_command(context: ArcContext) -> CommandContext | None:
    """The command of ``context`` whose function parameters are being resolved, when there is one.

    ``None`` in the body of the command's functions, in a query (also one performed from inside a command handler with
    the command's context), in work the command starts, and after the command ends.
    """
    if _current_command_context is None:  # pragma: no cover - an older cratis-arc
        legacy: Any = context.items.get(_LEGACY_COMMAND_ITEM)
        return legacy if isinstance(legacy, CommandContext) else None
    value: Any = _current_command_context()
    return value if isinstance(value, CommandContext) and value.context is context else None
