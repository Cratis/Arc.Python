# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Where audiences and suspensions come from.

Words: audiences are *granted* and *withdrawn*; parts are *suspended* and *resumed*. A source that changes tells the
application (``AvailabilityExtension.changed()``), so open ``/.cratis/availability`` sessions decide again. A source
that offers ``add_listener(callback)`` is subscribed to automatically.
"""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

__all__ = ["AudienceSource", "AudienceSubject", "InMemoryAvailability", "SuspensionSource"]


@dataclass(frozen=True)
class AudienceSubject:
    """Who audiences are asked for: the tenant and the user (the principal id) of the request."""

    tenant: str
    user: str
    application: Any = None


@runtime_checkable
class AudienceSource(Protocol):
    """Who holds which audience, over your storage.

    ``grants`` returns the names of the audiences the subject holds, from every level (the tenant, the user, the
    system) together: there is no precedence between levels. Return ``UNDECIDED`` when it cannot be decided; raise
    when the store is down (a retryable error for the caller, never a denial). Sync or async.
    """

    def grants(self, subject: AudienceSubject) -> Iterable[str] | Awaitable[Iterable[str]]: ...


@runtime_checkable
class SuspensionSource(Protocol):
    """The suspended paths: a module (``"Fleet"``), a feature (``"Fleet/Vessels"``), a slice
    (``"Fleet/Vessels/Dock"``) or the full name of a part. Sync or async; raise when the store is down."""

    def suspended(self) -> Iterable[str] | Awaitable[Iterable[str]]: ...


class InMemoryAvailability:
    """An audience source and a suspension source in memory, complete for specifications and samples::

        memory = InMemoryAvailability()
        memory.grant("Plus", tenant="acme")
        memory.grant("Admin", user="u1")
        memory.grant("Preview")  # the system level: everyone
        memory.suspend("Fleet/Vessels")
        memory.resume("Fleet/Vessels")

    Withdrawing at one level leaves the other levels alone. Every change tells the listeners.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._grants: set[tuple[str, str, str]] = set()
        self._suspended: set[str] = set()
        self._listeners: list[Callable[[], None]] = []

    @staticmethod
    def _level(tenant: str | None, user: str | None) -> tuple[str, str]:
        if tenant is not None and user is not None:
            raise ValueError("A grant is for a tenant, a user, or the system; not for both")
        if tenant is not None:
            return "tenant", tenant
        if user is not None:
            return "user", user
        return "system", ""

    def grant(self, audience: str, *, tenant: str | None = None, user: str | None = None) -> None:
        """Grant an audience to a tenant, a user, or (neither given) everyone."""
        with self._lock:
            self._grants.add((*self._level(tenant, user), audience))
        self._changed()

    def withdraw(self, audience: str, *, tenant: str | None = None, user: str | None = None) -> None:
        """Withdraw an audience at one level."""
        with self._lock:
            self._grants.discard((*self._level(tenant, user), audience))
        self._changed()

    def suspend(self, path: str) -> None:
        """Suspend a path."""
        with self._lock:
            self._suspended.add(path)
        self._changed()

    def resume(self, path: str) -> None:
        """Resume a suspended path."""
        with self._lock:
            self._suspended.discard(path)
        self._changed()

    def grants(self, subject: AudienceSubject) -> list[str]:
        with self._lock:
            held = {
                audience
                for kind, owner, audience in self._grants
                if kind == "system"
                or (kind == "tenant" and owner == subject.tenant)
                or (kind == "user" and owner == subject.user)
            }
        return sorted(held)

    def suspended(self) -> list[str]:
        with self._lock:
            return sorted(self._suspended)

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` after every change."""
        self._listeners.append(callback)

    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()
