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
    """Who audiences are asked for: the tenant and the user (the principal id) of the request, and the rehearsal it
    runs in (``None`` for production), so a source can return the grants made at the rehearsal level for it."""

    tenant: str
    user: str
    application: Any = None
    rehearsal: str | None = None


@runtime_checkable
class AudienceSource(Protocol):
    """Who holds which audience, over your storage.

    ``grants`` returns the names of the audiences the subject holds, from every level (the tenant, the user, the
    system, and the rehearsal the request runs in) together: there is no precedence between levels. Return
    ``UNDECIDED`` when it cannot be decided; raise when the store is down (a retryable error for the caller, never a
    denial). Sync or async.
    """

    def grants(self, subject: AudienceSubject) -> Iterable[str] | Awaitable[Iterable[str]]: ...


@runtime_checkable
class SuspensionSource(Protocol):
    """The suspended paths: a module (``"Fleet"``), a feature (``"Fleet/Vessels"``), a slice
    (``"Fleet/Vessels/Dock"``) or the full name of a part. Sync or async; raise when the store is down.

    A source that also suspends for one rehearsal offers ``suspended_in(rehearsal)``, asked on top of ``suspended()``
    while a request runs in that rehearsal.
    """

    def suspended(self) -> Iterable[str] | Awaitable[Iterable[str]]: ...


class InMemoryAvailability:
    """An audience source and a suspension source in memory, complete for specifications and samples::

        memory = InMemoryAvailability()
        memory.grant("Plus", tenant="acme")
        memory.grant("Admin", user="u1")
        memory.grant("Preview")  # the system level: everyone
        memory.grant("Beta", rehearsal="Staging")  # everyone, while in the rehearsal
        memory.suspend("Fleet/Vessels")
        memory.resume("Fleet/Vessels")
        memory.suspend("Fleet/Billing", rehearsal="Staging")

    Withdrawing at one level leaves the other levels alone. Every change tells the listeners.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._grants: set[tuple[str, str, str]] = set()
        self._suspended: set[str] = set()
        self._suspended_in: set[tuple[str, str]] = set()
        self._listeners: list[Callable[[], None]] = []

    @staticmethod
    def _level(tenant: str | None, user: str | None, rehearsal: str | None = None) -> tuple[str, str]:
        if sum(level is not None for level in (tenant, user, rehearsal)) > 1:
            raise ValueError("A grant is for a tenant, a user, a rehearsal or the system; not for more than one")
        if tenant is not None:
            return "tenant", tenant
        if user is not None:
            return "user", user
        if rehearsal is not None:
            return "rehearsal", rehearsal.lower()
        return "system", ""

    def grant(
        self, audience: str, *, tenant: str | None = None, user: str | None = None, rehearsal: str | None = None
    ) -> None:
        """Grant an audience to a tenant, a user, everyone in a rehearsal, or (none given) everyone."""
        with self._lock:
            self._grants.add((*self._level(tenant, user, rehearsal), audience))
        self._changed()

    def withdraw(
        self, audience: str, *, tenant: str | None = None, user: str | None = None, rehearsal: str | None = None
    ) -> None:
        """Withdraw an audience at one level."""
        with self._lock:
            self._grants.discard((*self._level(tenant, user, rehearsal), audience))
        self._changed()

    def suspend(self, path: str, *, rehearsal: str | None = None) -> None:
        """Suspend a path, for everyone or only while in ``rehearsal``."""
        with self._lock:
            if rehearsal is None:
                self._suspended.add(path)
            else:
                self._suspended_in.add((rehearsal.lower(), path))
        self._changed()

    def resume(self, path: str, *, rehearsal: str | None = None) -> None:
        """Resume a suspended path, at the level it was suspended."""
        with self._lock:
            if rehearsal is None:
                self._suspended.discard(path)
            else:
                self._suspended_in.discard((rehearsal.lower(), path))
        self._changed()

    def grants(self, subject: AudienceSubject) -> list[str]:
        with self._lock:
            held = {
                audience
                for kind, owner, audience in self._grants
                if kind == "system"
                or (kind == "tenant" and owner == subject.tenant)
                or (kind == "user" and owner == subject.user)
                or (kind == "rehearsal" and subject.rehearsal is not None and owner == subject.rehearsal.lower())
            }
        return sorted(held)

    def suspended(self) -> list[str]:
        with self._lock:
            return sorted(self._suspended)

    def suspended_in(self, rehearsal: str) -> list[str]:
        """The paths suspended only while in ``rehearsal``."""
        with self._lock:
            return sorted(path for name, path in self._suspended_in if name == rehearsal.lower())

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` after every change."""
        self._listeners.append(callback)

    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()
