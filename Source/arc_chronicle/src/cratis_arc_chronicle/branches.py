# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Branches through Arc: start, find, enter and end the branches of the tenant's event store.

A branch is a temporary fork of the event store for long-running processes and simulations: what is appended to it
stays out of its origin until it is merged. Ask for :class:`Branches` in a command handler, a query, ``provide`` or a
service, as ``IBranches`` is taken on .NET::

    async def simulate(branches: Branches, simulation_id: str) -> Branch:
        lease = BranchLease(duration=timedelta(hours=4), grace_period=timedelta(days=1))
        return await branches.start("Simulation", simulation_id, lease, tags=["pricing"])

Branches work on the catalog of the tenant's production namespace. A branch started while the work runs in a rehearsal
is a branch of that rehearsal and sees the rehearsal, not production. Work that runs in a branch cannot start another
branch (:class:`BranchCannotStartInABranch`). A branch is never selected by a caller: Arc ignores the
``x-cratis-branch`` header. Application code enters one to work in it::

    with branches.enter(branch):
        await arc.execute(ChangePrice(product, price))       # appends to the branch
        prices = await collection.find()                      # reads the branch's read models
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cratis_arc.rehearsals import PRODUCTION, RehearsalContext, RehearsalTrust
from cratis_arc.rehearsals.overlays import ReadModelOverlay, enter_read_model_overlay, enter_read_model_overlay_in
from cratis_arc.rehearsals.resolution import detached_context, rehearsal_of
from cratis_chronicle.branches import MAIN_ORIGIN, NAMESPACE_SEPARATOR, Branch, BranchLease, is_branch_namespace

if TYPE_CHECKING:
    from cratis_arc import ArcContext
    from cratis_chronicle import EventStore

    from .extension import Chronicle

__all__ = [
    "BranchCannotStartInABranch",
    "BranchOfAnotherNamespace",
    "Branches",
    "EnteredBranch",
    "branch_context",
    "branch_read_model_overlay",
    "entered_branch",
]

_UNAVAILABLE_FORK_POINT = 2**64 - 2
"""Sequence numbers from here up are Chronicle's markers for no sequence number, not a fork point."""


class BranchCannotStartInABranch(Exception):  # noqa: N818 - the name of the error on .NET
    """Work that runs in a branch tried to start another branch: there is no branch on a branch."""

    def __init__(self, name: str, namespace: str) -> None:
        self.name = name
        self.namespace = namespace
        super().__init__(
            f"Cannot start the branch '{name}' from '{namespace}': work that runs in a branch cannot start a branch"
        )


class BranchOfAnotherNamespace(Exception):  # noqa: N818
    """The work tried to enter a branch of a namespace that is not its tenant's."""

    def __init__(self, branch: str, namespace: str) -> None:
        self.branch = branch
        self.namespace = namespace
        super().__init__(f"The branch '{branch}' is not a branch of the namespace '{namespace}'")


@dataclass(frozen=True)
class EnteredBranch:
    """The branch the current work runs in."""

    branch: Branch
    rehearsal: RehearsalContext
    """What the branch's origin is: production, or the rehearsal it is a branch of."""


_entered: contextvars.ContextVar[EnteredBranch | None] = contextvars.ContextVar(
    "cratis_arc_chronicle_branch", default=None
)


def entered_branch() -> EnteredBranch | None:
    """The branch the current work runs in, entered with :meth:`Branches.enter`, or ``None``."""
    return _entered.get()


def _actual(fork_point: int) -> int | None:
    return fork_point if 0 <= fork_point < _UNAVAILABLE_FORK_POINT else None


def branch_read_model_overlay(branch: Branch) -> ReadModelOverlay:
    """The overlay that reads the read models of ``branch`` on top of those of its origin.

    A branch of production reads production as it was at its fork point; a branch of a rehearsal sees the rehearsal
    as it is now.
    """
    if branch.origin.casefold() == MAIN_ORIGIN.casefold():
        return ReadModelOverlay.for_branch(branch.id, None, _actual(branch.fork_point))
    return ReadModelOverlay.for_branch(branch.id, branch.origin)


def _production_of(namespace: str) -> str:
    return namespace.split(NAMESPACE_SEPARATOR, 1)[0]


class Branches:
    """The branches the work can start and enter: those of its tenant's production namespace, Arc's equivalent of
    ``IBranches`` on .NET.

    Resolve it by declaring a parameter annotated ``Branches``. Outside an operation, create it with
    ``Branches(chronicle, arc.context(tenant_id=...))``.
    """

    def __init__(self, chronicle: Chronicle, context: ArcContext | None = None) -> None:
        self._chronicle = chronicle
        self._context = context

    @property
    def _namespace(self) -> str:
        assert self._chronicle.arc is not None
        return self._chronicle.namespace_of(self._context or self._chronicle.arc.context())

    async def _production(self) -> Any:
        return (await self._chronicle.open_production(self._namespace)).branches

    def _ensure_not_in_a_branch(self, name: str) -> None:
        entered = _entered.get()
        if entered is not None:
            raise BranchCannotStartInABranch(name, entered.branch.namespace)

    async def start(
        self,
        name: str,
        branch_id: str,
        lease: BranchLease,
        *,
        rehearsal: str | None = None,
        tags: Iterable[str] = (),
    ) -> Branch:
        """Start the branch ``name`` with the application's ``branch_id``, held by ``lease``, and return it.

        It is a branch of the rehearsal the work runs in, or of ``rehearsal`` when given, otherwise of production.
        The lease is required; there is no default and no upper limit.

        Raises:
            BranchCannotStartInABranch: The work runs in a branch.
        """
        self._ensure_not_in_a_branch(name)
        if rehearsal is None:
            current = rehearsal_of(self._context).rehearsal
            rehearsal = current.name if current is not None else None
        if rehearsal is not None:
            assert self._chronicle.arc is not None
            declared = self._chronicle.arc.rehearsals.get(rehearsal)
            if declared is not None:
                # Chronicle starts a branch of a rehearsal it has in its catalog.
                await self._chronicle.ensure_registered(self._namespace, declared)
                rehearsal = declared.name
        branches = await self._production()
        return await branches.start(name, branch_id, lease, rehearsal=rehearsal, tags=tags)  # type: ignore[no-any-return]

    async def get(self, name: str, branch_id: str) -> Branch | None:
        """The branch ``name`` with the id ``branch_id``, or ``None`` if there is none."""
        return await (await self._production()).get(name, branch_id)  # type: ignore[no-any-return]

    async def get_open(self, name: str) -> list[Branch]:
        """The branches named ``name`` that are active, expiring or expired."""
        return await (await self._production()).get_open(name)  # type: ignore[no-any-return]

    async def register_rehearsal(self, rehearsal: str, *, allow_merge: bool = False) -> None:
        """Register a rehearsal with its merge setting; Arc registers the declared ones itself."""
        await (await self._production()).register_rehearsal(rehearsal, allow_merge=allow_merge)

    async def for_rehearsal(self, rehearsal: str) -> EventStore:
        """The event store as seen from within ``rehearsal``."""
        return await (await self._production()).for_rehearsal(rehearsal)  # type: ignore[no-any-return]

    async def merge_rehearsal(self, rehearsal: str, events: Iterable[int] | None = None) -> None:
        """Merge a rehearsal registered with ``allow_merge=True`` into production, which deletes the rehearsal."""
        await (await self._production()).merge_rehearsal(rehearsal, events)

    async def event_store_of(self, branch: Branch) -> EventStore:
        """The event store as seen from within ``branch``: its event sequences append to the branch. Its reactors,
        only those that opt in for the branch's name, run in the branch."""
        return await self._chronicle.open_branch(self._check(branch))

    def _check(self, branch: Branch) -> EnteredBranch:
        namespace = self._namespace
        if not is_branch_namespace(branch.namespace) or _production_of(branch.namespace) != namespace:
            raise BranchOfAnotherNamespace(branch.name, namespace)
        rehearsal = PRODUCTION
        if branch.origin.casefold() != MAIN_ORIGIN.casefold():
            assert self._chronicle.arc is not None
            declared = self._chronicle.arc.rehearsals.get(branch.origin)
            if declared is not None:
                rehearsal = RehearsalContext(declared, trust=RehearsalTrust.SCOPE)
        return EnteredBranch(branch, rehearsal)

    @contextmanager
    def enter(self, branch: Branch) -> Iterator[Branch]:
        """Run the block in ``branch``: the event store the work resolves, and what its commands append to, is the
        branch's, and its read models are read through the branch's overlay (:func:`branch_read_model_overlay`).

        Raises:
            BranchOfAnotherNamespace: ``branch`` is not a branch of the tenant's namespace.
        """
        token = _entered.set(self._check(branch))
        try:
            with enter_read_model_overlay(branch_read_model_overlay(branch)):
                yield branch
        finally:
            _entered.reset(token)


def branch_context(entered: EnteredBranch) -> contextvars.Context:
    """A detached context for the work of a branch's event store, such as the reactors that opt in to it: in the
    branch's origin, with the branch entered."""
    context = detached_context(entered.rehearsal)
    context.run(_entered.set, entered)
    enter_read_model_overlay_in(context, branch_read_model_overlay(entered.branch))
    return context
