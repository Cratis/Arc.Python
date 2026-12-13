# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""What a rehearsal is: its name, its declaration, the permission to override availability and the context a request
runs in. Nothing here depends on a request, so the context of an operation can carry it."""

from __future__ import annotations

import enum
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "PRODUCTION",
    "RESERVED_NAMES",
    "DuplicateRehearsal",
    "InvalidRehearsalName",
    "OverridePermission",
    "Rehearsal",
    "RehearsalAccess",
    "RehearsalContext",
    "RehearsalGates",
    "RehearsalOverrides",
    "RehearsalTrust",
    "Rehearsals",
    "is_valid_rehearsal_name",
    "physical_name",
]

RESERVED_NAMES: tuple[str, ...] = ("Production", "Main")
"""Names that are never a rehearsal, whatever their case."""

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,31}$")


def is_valid_rehearsal_name(value: object) -> bool:
    """Whether ``value`` is a valid rehearsal name: a letter, then up to 31 letters, digits or dashes, and not
    ``Production`` or ``Main`` in any case.

    >>> is_valid_rehearsal_name("Staging"), is_valid_rehearsal_name("production"), is_valid_rehearsal_name("1st")
    (True, False, False)
    """
    return (
        isinstance(value, str)
        and _NAME.fullmatch(value) is not None
        and value.lower() not in (n.lower() for n in RESERVED_NAMES)
    )


def physical_name(name: str) -> str:
    """The lowercase form of a rehearsal name, used in physical names such as ``~staging``."""
    return name.lower()


class InvalidRehearsalName(ValueError):
    """A rehearsal was declared with a name that is not valid or is reserved."""

    def __init__(self, name: object) -> None:
        super().__init__(
            f"'{name}' is not a valid rehearsal name: it must start with a letter, be followed by up to 31 letters, "
            "digits or dashes, and not be 'Production' or 'Main'"
        )


class DuplicateRehearsal(ValueError):
    """A rehearsal was declared twice, names compared without regard to case."""

    def __init__(self, name: str) -> None:
        super().__init__(f"The rehearsal '{name}' is already declared")


class OverridePermission(enum.Enum):
    """How far a caller may override availability for its own requests.

    ``NONE`` drops overrides, ``NARROW`` keeps only what switches audiences and parts off, ``WIDEN`` keeps all.
    Suspensions are never overridable.
    """

    NONE = "none"
    NARROW = "narrow"
    WIDEN = "widen"

    @classmethod
    def parse(cls, value: object) -> OverridePermission:
        """The permission of a wire value (``none``, ``narrow``, ``widen``, or the member name); ``NONE`` otherwise."""
        if isinstance(value, OverridePermission):
            return value
        if isinstance(value, str):
            for member in cls:
                if value in (member.value, member.name, member.name.capitalize()):
                    return member
        return cls.NONE

    @property
    def rank(self) -> int:
        return {"none": 0, "narrow": 1, "widen": 2}[self.value]

    def at_most(self, other: OverridePermission) -> OverridePermission:
        """The lesser of the two permissions."""
        return self if self.rank <= other.rank else other


class RehearsalAccess(enum.Enum):
    """Whether a caller may select a rehearsal and, when not, who to ask.

    The value is the wire form ``GET /.cratis/rehearsals`` reports in ``access``.
    """

    SELECTABLE = "selectable"
    """The caller may select it."""
    NOT_AVAILABLE = "not-available"
    """It is not available to the caller: the operator grants the audiences it is available for."""
    FORBIDDEN = "forbidden"
    """The caller does not satisfy its policy, or the application does not let anyone select it: ask the application
    owner."""


Policy = Callable[..., Any]
"""An authorization policy, ``(context) -> bool | str | None``, as commands and queries use them."""


def _gates(
    available_for: str | Sequence[str] | None, available: Mapping[str, Any] | Sequence[Any] | None
) -> tuple[dict[str, Any], ...]:
    """The availability gates of a declaration: ``available_for`` (any of the audiences) first, then ``available``."""
    from ..availability.declaration import gate_of

    gates: list[dict[str, Any]] = []
    if available_for is not None:
        audiences = [available_for] if isinstance(available_for, str) else list(available_for)
        audiences = [a.strip() for a in audiences if isinstance(a, str) and a.strip()]
        expression = gate_of(for_=audiences) if audiences else None
        if expression is not None:
            gates.append(expression)
    if available is not None:
        for gate in [available] if isinstance(available, Mapping) else list(available):
            if not isinstance(gate, Mapping) or "kind" not in gate:
                raise TypeError(f"An availability gate is an expression such as gate_of(for_='Testers'), got {gate!r}")
            gates.append(dict(gate))
    return tuple(gates)


def _policy(authorize: str | Policy | None) -> str | Policy | None:
    if authorize is None:
        return None
    if isinstance(authorize, str):
        return authorize.strip() or None
    if not callable(authorize):
        raise TypeError(f"'authorize' is a policy name or a policy, got {authorize!r}")
    return authorize


@dataclass(frozen=True, eq=False)
class RehearsalGates:
    """Who may select a rehearsal, or override availability in one: availability first, then authorization.

    Args:
        availability: Gate expressions (``cratis-availability-manifest`` shape); every one must hold. The caller's
            audiences are evaluated as in production: tenant, user and system grants only.
        policy: The name of a policy added with :meth:`~cratis_arc.Arc.add_policy`, or a policy itself.
    """

    availability: tuple[dict[str, Any], ...] = ()
    policy: str | Policy | None = None

    @classmethod
    def of(
        cls,
        *,
        available_for: str | Sequence[str] | None = None,
        available: Mapping[str, Any] | Sequence[Any] | None = None,
        authorize: str | Policy | None = None,
    ) -> RehearsalGates:
        return cls(_gates(available_for, available), _policy(authorize))

    @property
    def is_declared(self) -> bool:
        """Whether a gate is declared; with none, nobody passes outside Development."""
        return bool(self.availability) or self.policy is not None


@dataclass(frozen=True, eq=False)
class RehearsalOverrides:
    """How far, and for whom, a rehearsal lets callers override availability. Outside Development overrides are only
    possible inside a rehearsal that declares them; production always runs as declared.

    Args:
        permission: ``narrow`` (switch off only) or ``widen`` (switch on and off); ``none`` allows nothing.
        gates: Who gets the permission: the :class:`RehearsalGates` the caller must pass.
    """

    permission: OverridePermission = OverridePermission.NONE
    gates: RehearsalGates = field(default_factory=RehearsalGates)

    @classmethod
    def allow(
        cls,
        permission: OverridePermission | str,
        *,
        available_for: str | Sequence[str] | None = None,
        available: Mapping[str, Any] | Sequence[Any] | None = None,
        authorize: str | Policy | None = None,
    ) -> RehearsalOverrides:
        """Let callers who are ``available_for`` and pass ``authorize`` override availability as far as
        ``permission`` goes::

            RehearsalOverrides.allow("narrow", available_for="Testers", authorize="RehearsalUsers")
        """
        return cls(
            OverridePermission.parse(permission),
            RehearsalGates.of(available_for=available_for, available=available, authorize=authorize),
        )


NO_OVERRIDES = RehearsalOverrides()


class RehearsalTrust(enum.Enum):
    """Why the rehearsal and the overrides of a request were accepted."""

    DEFAULT = "Default"
    """Production, without overrides."""
    DEVELOPMENT = "Development"
    """A Development host accepts the headers as sent."""
    POLICY = "Policy"
    """The application lock, the rehearsal's gates and the switching policy allowed the caller."""
    SCOPE = "Scope"
    """Work outside a request entered the rehearsal in code."""
    PROOF = "Proof"
    """AuthProxy's verified forwarded identity proof (``v3``) covers the rehearsal and the overrides: AuthProxy
    confirmed them with the application."""


def _cleaned(values: Iterable[str], *, strip_slashes: bool = False) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for value in values:
        if not isinstance(value, str) or not value.strip():
            continue
        cleaned = value.strip().strip("/") if strip_slashes else value.strip()
        if cleaned:
            seen.setdefault(cleaned, None)
    return tuple(seen)


@dataclass(frozen=True)
class Rehearsal:
    """A rehearsal the application declares.

    Args:
        name: The rehearsal name; see :func:`is_valid_rehearsal_name`.
        description: What the rehearsal is for, shown by tooling.
        grants: Audiences every caller holds while in the rehearsal, on top of their real grants.
        suspends: Module, feature or slice paths (``"Payments/Settlement"``) suspended in the rehearsal. A suspension
            can never be overridden.
        access: Who may select it outside Development. With no gate, nobody may.
        overrides: Who may override availability inside it, and how far.
        allow_merge: Whether Chronicle may merge the rehearsal into production; off unless opted in.
    """

    name: str
    description: str = ""
    grants: tuple[str, ...] = ()
    suspends: tuple[str, ...] = ()
    access: RehearsalGates = field(default_factory=RehearsalGates, compare=False)
    overrides: RehearsalOverrides = field(default=NO_OVERRIDES, compare=False)
    allow_merge: bool = field(default=False, compare=False)

    @classmethod
    def declare(
        cls,
        name: str,
        *,
        description: str = "",
        grants: Iterable[str] = (),
        suspends: Iterable[str] = (),
        available_for: str | Sequence[str] | None = None,
        available: Mapping[str, Any] | Sequence[Any] | None = None,
        authorize: str | Policy | None = None,
        overrides: RehearsalOverrides | None = None,
        allow_merge: bool = False,
    ) -> Rehearsal:
        """A rehearsal with its name checked and its audiences and paths cleaned (blanks and duplicates removed).

        Raises:
            InvalidRehearsalName: The name is not valid or is reserved.
        """
        if not is_valid_rehearsal_name(name):
            raise InvalidRehearsalName(name)
        if overrides is not None and not isinstance(overrides, RehearsalOverrides):
            raise TypeError(f"'overrides' is a RehearsalOverrides, got {overrides!r}")
        return cls(
            name=name,
            description=description or "",
            grants=_cleaned(grants),
            suspends=_cleaned(suspends, strip_slashes=True),
            access=RehearsalGates.of(available_for=available_for, available=available, authorize=authorize),
            overrides=overrides or NO_OVERRIDES,
            allow_merge=bool(allow_merge),
        )

    @property
    def physical_name(self) -> str:
        return physical_name(self.name)

    def matches(self, name: str | None) -> bool:
        """Whether ``name`` names this rehearsal, without regard to case."""
        return name is not None and name.lower() == self.name.lower()

    def to_wire(self, access: RehearsalAccess | None = None) -> dict[str, object]:
        """What ``GET /.cratis/rehearsals`` lists for the rehearsal, with the caller's ``access`` when given."""
        wire: dict[str, object] = {
            "name": self.name,
            "description": self.description,
            "grants": list(self.grants),
            "suspends": list(self.suspends),
        }
        if access is not None:
            wire["access"] = access.value
        return wire


class Rehearsals:
    """The rehearsals an application declares, looked up without regard to case."""

    def __init__(self, rehearsals: Sequence[Rehearsal] = ()) -> None:
        self._all: list[Rehearsal] = []
        for rehearsal in rehearsals:
            self.add(rehearsal)

    def add(self, rehearsal: Rehearsal) -> Rehearsal:
        """Declare a rehearsal.

        Raises:
            InvalidRehearsalName: The name is not valid or is reserved.
            DuplicateRehearsal: A rehearsal with the same name is declared.
        """
        if not is_valid_rehearsal_name(rehearsal.name):
            raise InvalidRehearsalName(rehearsal.name)
        if self.get(rehearsal.name) is not None:
            raise DuplicateRehearsal(rehearsal.name)
        self._all.append(rehearsal)
        return rehearsal

    @property
    def all(self) -> list[Rehearsal]:
        """Every declared rehearsal, in declaration order."""
        return list(self._all)

    def get(self, name: str | None) -> Rehearsal | None:
        """The rehearsal of ``name``, without regard to case, or ``None``."""
        return next((r for r in self._all if r.matches(name)), None)

    def __len__(self) -> int:
        return len(self._all)

    def __iter__(self) -> Iterator[Rehearsal]:
        return iter(list(self._all))


@dataclass(frozen=True)
class RehearsalContext:
    """The rehearsal an operation runs in, the availability overrides it carries and how far they may apply.

    Args:
        rehearsal: The rehearsal, or ``None`` for production.
        availability_overrides: The ``x-cratis-availability-overrides`` value, still encoded, or ``None``.
        override_permission: How far the overrides may change availability.
        trust: Why the rehearsal and overrides were accepted.
    """

    rehearsal: Rehearsal | None = None
    availability_overrides: str | None = None
    override_permission: OverridePermission = OverridePermission.NONE
    trust: RehearsalTrust = RehearsalTrust.DEFAULT

    @property
    def name(self) -> str | None:
        """The rehearsal name, or ``None`` for production."""
        return self.rehearsal.name if self.rehearsal is not None else None

    @property
    def is_production(self) -> bool:
        return self.rehearsal is None

    @property
    def is_non_default(self) -> bool:
        """Whether the operation runs in a rehearsal or with overrides it may apply."""
        return self.rehearsal is not None or (
            self.availability_overrides is not None and self.override_permission is not OverridePermission.NONE
        )


PRODUCTION = RehearsalContext()
"""Production: no rehearsal, no overrides."""
