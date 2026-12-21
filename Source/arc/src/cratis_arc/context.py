# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The context a command or query runs in: correlation, tenant, caller and services."""

from __future__ import annotations

import contextvars
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .rehearsals.model import PRODUCTION, RehearsalContext
from .results import Paging, Sorting

if TYPE_CHECKING:
    from .application import Arc

__all__ = ["DEFAULT_TENANT", "ArcContext", "Claim", "Principal", "QueryContext", "current_context"]

DEFAULT_TENANT = "Default"


@dataclass(frozen=True)
class Claim:
    type: str
    value: str


@dataclass(frozen=True)
class Principal:
    """The caller. ``ANONYMOUS`` when no authentication handler recognized the request.

    ``actor`` is who acts on the caller's behalf in an on-behalf session, such as a support person: the caller is the
    represented user, whose roles authorize the request; the actor's never do.
    """

    id: str = ""
    name: str = ""
    roles: tuple[str, ...] = ()
    claims: tuple[Claim, ...] = ()
    is_authenticated: bool = False
    identity_provider: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict)
    actor: Principal | None = None

    @property
    def is_acted_on_behalf_of(self) -> bool:
        """Whether an actor acts on behalf of this principal."""
        return self.actor is not None

    def is_in_role(self, role: str) -> bool:
        """Whether the caller holds an exact role. Malformed role data grants nothing."""
        roles = self.roles
        if isinstance(roles, (str, bytes, bytearray, Mapping)):
            return False
        try:
            entries = tuple(roles)
        except Exception:  # Unreadable roles must not authorize the caller.
            return False
        return all(isinstance(entry, str) for entry in entries) and role in entries

    def claim(self, claim_type: str) -> str | None:
        for claim in self.claims:
            if claim.type == claim_type:
                return claim.value
        return None

    def claims_of(self, claim_type: str) -> list[str]:
        return [c.value for c in self.claims if c.type == claim_type]


ANONYMOUS = Principal()


@dataclass
class QueryContext:
    """What a query was asked for beyond its arguments: paging, sorting and the requested transfer mode."""

    paging: Paging = field(default_factory=Paging)
    sorting: Sorting = field(default_factory=Sorting)
    arguments: dict[str, Any] = field(default_factory=dict)
    total_items: int | None = None


@dataclass
class ArcContext:
    """The context of one Arc operation.

    Inject it into a command handler or a query by declaring a parameter annotated ``ArcContext``.
    ``rehearsal`` is the rehearsal the operation runs in, with its availability overrides; production by default.
    """

    arc: Arc
    correlation_id: uuid.UUID = field(default_factory=uuid.uuid4)
    tenant_id: str = DEFAULT_TENANT
    principal: Principal = ANONYMOUS
    headers: Mapping[str, str] = field(default_factory=dict)
    query: QueryContext | None = None
    items: dict[Any, Any] = field(default_factory=dict)
    allowed_severity: int | None = None
    rehearsal: RehearsalContext = PRODUCTION

    @property
    def is_default_tenant(self) -> bool:
        return is_default_tenant(self.tenant_id)

    def resolve(self, annotation: Any) -> Any:
        """Resolve a service by its type annotation."""
        return self.arc.services.resolve(annotation, self)


def is_default_tenant(tenant: str | None) -> bool:
    return tenant is None or tenant == "" or tenant.lower() == "default"


_current: contextvars.ContextVar[ArcContext | None] = contextvars.ContextVar("cratis_arc_context", default=None)


def current_context() -> ArcContext | None:
    """The context of the operation running on this task, or ``None`` outside one."""
    return _current.get()


def set_current_context(context: ArcContext | None) -> contextvars.Token[ArcContext | None]:
    return _current.set(context)


def reset_current_context(token: contextvars.Token[ArcContext | None]) -> None:
    _current.reset(token)


class _CommandScope:
    """The command whose functions' parameters are being resolved. Withdrawn, never reused, once resolution ends, so
    a task that copied it while it was open does not keep the command."""

    __slots__ = ("command_context", "open")

    def __init__(self, command_context: Any) -> None:
        self.command_context = command_context
        self.open = True


_command: contextvars.ContextVar[_CommandScope | None] = contextvars.ContextVar("cratis_arc_command", default=None)


def current_command_context() -> Any:
    """The ``CommandContext`` of the command whose function parameters are being resolved on this task, or ``None``.

    Only while the parameters of the command's own functions (``provide``, its validators and ``handle``) are resolved:
    never in the body of those functions, in a query, in work they start, or after the command ends.
    """
    scope = _command.get()
    return scope.command_context if scope is not None and scope.open else None


def open_command_scope(command_context: Any) -> tuple[contextvars.Token[_CommandScope | None], _CommandScope]:
    """Expose ``command_context`` through :func:`current_command_context` until :func:`close_command_scope`."""
    scope = _CommandScope(command_context)
    return _command.set(scope), scope


def close_command_scope(opened: tuple[contextvars.Token[_CommandScope | None], _CommandScope]) -> None:
    token, scope = opened
    scope.open = False
    _command.reset(token)


def mask_command_scope() -> contextvars.Token[_CommandScope | None]:
    """Hide any command scope, for work that is not the command's own parameter resolution."""
    return _command.set(None)


def unmask_command_scope(token: contextvars.Token[_CommandScope | None]) -> None:
    _command.reset(token)
