# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Conditions of an availability ``when``.

The restricted form is data, shared with the other Arc implementations and with Screenplay: build it with the
functions of :class:`Condition`. A path reads the context: ``"tenant"``, ``"identity.user"``,
``"arguments.vesselId"`` (the wire name, camelCase) or ``"vessel.package"`` for a provided value::

    @available(when=Condition.equal("vessel.package", "Plus"))

Anything the restricted form cannot say is a :class:`NamedCondition`: an object (or class) with
``evaluate(read)``, sync or async, returning an :class:`Outcome`. ``read(path)`` returns the value or :data:`ABSENT`;
an absent value is unknown, and unknown never opens a gate.
"""

from __future__ import annotations

import enum
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol, runtime_checkable

__all__ = ["ABSENT", "Condition", "NamedCondition", "Outcome", "condition_name"]


class Outcome(enum.Enum):
    """The three values of an availability expression. Only ``AVAILABLE`` opens a gate."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


class _Absent:
    def __repr__(self) -> str:
        return "ABSENT"

    def __bool__(self) -> bool:
        return False


ABSENT: Any = _Absent()
"""A context value that is not there. Reading it is unknown, for every operator."""

Operand = str | int | float | bool


@runtime_checkable
class NamedCondition(Protocol):
    """A condition the restricted data cannot express. ``description`` (optional) is shown by the manifest."""

    def evaluate(self, read: Callable[[str], Awaitable[Any]]) -> Outcome | Awaitable[Outcome]: ...


def condition_name(condition: Any) -> str:
    """The name a named condition is known by in the manifest: its qualified class name."""
    cls = condition if isinstance(condition, type) else type(condition)
    return f"{cls.__module__}.{cls.__qualname__}"


def _compare(path: str, operator: str, operands: Sequence[Operand]) -> dict[str, Any]:
    return {"kind": "compare", "path": path, "operator": operator, "operands": list(operands)}


class Condition:
    """Builders of the restricted condition data (``cratis-availability-manifest`` conditions)."""

    @staticmethod
    def is_true(path: str) -> dict[str, Any]:
        """The value at ``path`` is ``True``."""
        return _compare(path, "isTrue", [])

    @staticmethod
    def equal(path: str, operand: Operand) -> dict[str, Any]:
        """The value at ``path`` equals ``operand``."""
        return _compare(path, "equal", [operand])

    @staticmethod
    def not_equal(path: str, operand: Operand) -> dict[str, Any]:
        """The value at ``path`` is present and differs from ``operand``."""
        return _compare(path, "notEqual", [operand])

    @staticmethod
    def in_(path: str, operands: Sequence[Operand]) -> dict[str, Any]:
        """The value at ``path`` is one of ``operands``."""
        return _compare(path, "in", operands)

    @staticmethod
    def not_in(path: str, operands: Sequence[Operand]) -> dict[str, Any]:
        """The value at ``path`` is present and none of ``operands``."""
        return _compare(path, "notIn", operands)

    @staticmethod
    def greater_than(path: str, operand: int | float | str) -> dict[str, Any]:
        """The value at ``path`` is greater than ``operand``."""
        return _compare(path, "greaterThan", [operand])

    @staticmethod
    def at_least(path: str, operand: int | float | str) -> dict[str, Any]:
        """The value at ``path`` is at least ``operand``."""
        return _compare(path, "greaterThanOrEqual", [operand])

    @staticmethod
    def less_than(path: str, operand: int | float | str) -> dict[str, Any]:
        """The value at ``path`` is less than ``operand``."""
        return _compare(path, "lessThan", [operand])

    @staticmethod
    def at_most(path: str, operand: int | float | str) -> dict[str, Any]:
        """The value at ``path`` is at most ``operand``."""
        return _compare(path, "lessThanOrEqual", [operand])

    @staticmethod
    def all(*items: dict[str, Any]) -> dict[str, Any]:
        """Every condition holds."""
        if not items:
            raise ValueError("Condition.all needs at least one condition")
        return {"kind": "all", "items": list(items)}

    @staticmethod
    def any(*items: dict[str, Any]) -> dict[str, Any]:
        """Any condition holds."""
        if not items:
            raise ValueError("Condition.any needs at least one condition")
        return {"kind": "any", "items": list(items)}
