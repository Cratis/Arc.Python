# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Declaring a gate with the words of the language: ``for``, ``not``, ``with`` and ``when``.

The same words are used on a command, a read model, a query, a scope and a block::

    @available(for_=["Plus", "Admin"], not_="Preview", with_="Reported")
    @available(when=HasPaidInvoice)
    @command
    class DockVessel(BaseModel): ...

Every word holds; ``@available`` can be stacked, and every line holds too.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from ..artifacts import QueryFunction
from .condition import condition_name

__all__ = ["available", "gate_of", "named_conditions"]

T = TypeVar("T")

_NAMED: dict[str, Any] = {}


def named_conditions() -> dict[str, Any]:
    """Every named condition declared so far, by name."""
    return dict(_NAMED)


def _names(value: str | Sequence[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value]


def _condition(value: Any) -> dict[str, Any]:
    if isinstance(value, dict) and "kind" in value:
        return value
    if callable(getattr(value, "evaluate", None)):
        name = condition_name(value)
        instance = value() if isinstance(value, type) else value
        _NAMED[name] = instance
        description = getattr(instance, "description", "")
        if callable(description):
            description = description()
        if not description:
            description = inspect.getdoc(value if isinstance(value, type) else type(value)) or ""
            description = description.split("\n\n")[0].replace("\n", " ").strip()
        return {"kind": "named", "name": name, "description": str(description)}
    raise TypeError(f"A 'when' is condition data (Condition...) or an object with evaluate(read), got {value!r}")


def gate_of(
    for_: str | Sequence[str] | None = None,
    not_: str | Sequence[str] | None = None,
    with_: str | Sequence[str] | None = None,
    when: Any = None,
) -> dict[str, Any] | None:
    """The gate expression of one declaration line, or ``None`` when it says nothing.

    ``for_``: an audience, or audiences of which one is enough. ``not_``: audiences none of which may be held.
    ``with_``: named blocks. ``when``: a condition (data or a named condition).
    """
    expressions: list[dict[str, Any]] = []
    audiences = _names(for_)
    if len(audiences) == 1:
        expressions.append({"kind": "for", "audience": audiences[0]})
    elif audiences:
        expressions.append({"kind": "any", "items": [{"kind": "for", "audience": a} for a in audiences]})
    expressions.extend({"kind": "not", "audience": a} for a in _names(not_))
    expressions.extend({"kind": "with", "block": b} for b in _names(with_))
    if when is not None:
        expressions.append({"kind": "when", "condition": _condition(when)})
    return _combine(expressions)


def _combine(expressions: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not expressions:
        return None
    if len(expressions) == 1:
        return expressions[0]
    return {"kind": "all", "items": expressions}


def _items(expression: dict[str, Any] | None) -> list[dict[str, Any]]:
    if expression is None:
        return []
    if expression.get("kind") == "all":
        return list(expression["items"])
    return [expression]


def available(
    *,
    for_: str | Sequence[str] | None = None,
    not_: str | Sequence[str] | None = None,
    with_: str | Sequence[str] | None = None,
    when: Any = None,
) -> Callable[[T], T]:
    """Gate a command, a read model (all its queries) or one query function.

    Works above or below ``@command``, ``@read_model`` and ``@query``. The gate is kept on
    ``__arc_availability__`` as a ``cratis-availability-manifest`` expression.
    """
    line = gate_of(for_, not_, with_, when)

    def decorate(target: T) -> T:
        holder: Any = target
        if isinstance(target, staticmethod) and not isinstance(target, QueryFunction):
            holder = target.__func__
        if isinstance(holder, type):
            existing = holder.__dict__.get("__arc_availability__")
        else:
            existing = getattr(holder, "__arc_availability__", None)
        # Decorators apply bottom-up; putting the new line first keeps the source order.
        combined = _combine(_items(line) + _items(existing))
        holder.__arc_availability__ = combined
        if isinstance(holder, QueryFunction):
            holder.function.__arc_availability__ = combined  # type: ignore[attr-defined]
        return target

    return decorate
