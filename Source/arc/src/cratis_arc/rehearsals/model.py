# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""What a rehearsal is: its name, its declaration, the permission to override availability and the context a request
runs in. Nothing here depends on a request, so the context of an operation can carry it."""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

__all__ = [
    "PRODUCTION",
    "RESERVED_NAMES",
    "DuplicateRehearsal",
    "InvalidRehearsalName",
    "OverridePermission",
    "Rehearsal",
    "RehearsalContext",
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


class RehearsalTrust(enum.Enum):
    """Why the rehearsal and the overrides of a request were accepted."""

    DEFAULT = "Default"
    """Production, without overrides."""
    DEVELOPMENT = "Development"
    """A Development host accepts the headers as sent."""
    POLICY = "Policy"
    """The application lock and the switching policy allowed the caller."""
    SCOPE = "Scope"
    """Work outside a request entered the rehearsal in code."""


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
    """

    name: str
    description: str = ""
    grants: tuple[str, ...] = ()
    suspends: tuple[str, ...] = ()

    @classmethod
    def declare(
        cls, name: str, *, description: str = "", grants: Iterable[str] = (), suspends: Iterable[str] = ()
    ) -> Rehearsal:
        """A rehearsal with its name checked and its audiences and paths cleaned (blanks and duplicates removed).

        Raises:
            InvalidRehearsalName: The name is not valid or is reserved.
        """
        if not is_valid_rehearsal_name(name):
            raise InvalidRehearsalName(name)
        return cls(
            name=name,
            description=description or "",
            grants=_cleaned(grants),
            suspends=_cleaned(suspends, strip_slashes=True),
        )

    @property
    def physical_name(self) -> str:
        return physical_name(self.name)

    def matches(self, name: str | None) -> bool:
        """Whether ``name`` names this rehearsal, without regard to case."""
        return name is not None and name.lower() == self.name.lower()

    def to_wire(self) -> dict[str, object]:
        """What ``GET /.cratis/rehearsals`` lists for the rehearsal."""
        return {
            "name": self.name,
            "description": self.description,
            "grants": list(self.grants),
            "suspends": list(self.suspends),
        }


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
