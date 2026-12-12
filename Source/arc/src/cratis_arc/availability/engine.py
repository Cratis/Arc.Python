# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The availability engine: a port of the Arc on .NET engine, with the same three values and order of decision.

It decides over manifest-shaped expressions (``{"kind": "for", "audience": "Plus"}``...), so declared code and a
manifest file are decided by one mechanism. Only ``AVAILABLE`` opens a gate: an unknown (an absent value, audiences
that cannot be decided) denies exactly as an unavailable does. Values are read lazily and at most once per decision.
A decision that cannot be made (a source failed) raises :class:`AvailabilityFailure`; it is never a denial.
"""

from __future__ import annotations

import enum
import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..naming import snake
from ..wire import encode
from .condition import ABSENT, Outcome

__all__ = [
    "UNDECIDED",
    "AvailabilityFailure",
    "Decision",
    "DecisionKind",
    "Environment",
    "Part",
    "covers",
    "decide",
    "part_path",
    "suspended_by",
]


class _Undecided:
    def __repr__(self) -> str:
        return "UNDECIDED"


UNDECIDED: Any = _Undecided()
"""What an audience provider returns when the audiences cannot be decided: every ``for``/``not`` is unknown."""


class AvailabilityFailure(Exception):
    """The decision could not be made: a source or a value provider failed, or blocks refer to each other."""


def part_path(module: str, feature: str, slice: str, name: str) -> str:
    """The path of a part: its module, feature and slice that are not empty, then its full name, joined with ``/``."""
    location = [s for s in (module, feature, slice) if s]
    return "/".join([*location, name])


def covers(path: str, part_path_: str, name: str) -> bool:
    """Whether a suspended path covers a part: equal, a whole-segment prefix, or the full name of the part."""
    return part_path_ == path or part_path_.startswith(path + "/") or name == path


@dataclass(frozen=True)
class Part:
    """A command or a query, with the gates down its path (outermost first)."""

    name: str
    kind: str
    module: str = ""
    feature: str = ""
    slice: str = ""
    gates: tuple[dict[str, Any], ...] = ()
    owner: str | None = None

    @property
    def path(self) -> str:
        return part_path(self.module, self.feature, self.slice, self.name)

    @property
    def owner_path(self) -> str | None:
        return part_path(self.module, self.feature, self.slice, self.owner) if self.owner else None


class DecisionKind(enum.Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"
    SUSPENDED = "suspended"


@dataclass(frozen=True)
class Decision:
    """What was decided, and the causes of a closed gate (for logs; never sent to the caller)."""

    kind: DecisionKind
    causes: tuple[str, ...] = ()

    @property
    def is_available(self) -> bool:
        return self.kind is DecisionKind.AVAILABLE

    @property
    def reason(self) -> str | None:
        """``None`` when available, ``Suspended``, or ``NotAvailable`` for an unavailable or unknown decision."""
        if self.kind is DecisionKind.AVAILABLE:
            return None
        return "Suspended" if self.kind is DecisionKind.SUSPENDED else "NotAvailable"


AudienceProvider = Callable[[], Awaitable[Any]]
ValueReader = Callable[[dict[str, Any]], Awaitable[Any]]


@dataclass
class Environment:
    """What a decision reads.

    Args:
        ambient: Values that always come from the server (``tenant``, ``identity``, ``arguments``). Nothing a provider
            or an argument says replaces them.
        audiences: Returns the audience names held, or :data:`UNDECIDED`; raises when they cannot be read.
        values: Providers of further context values by name; each gets ``ambient`` and returns the value or
            :data:`ABSENT`, or raises.
        blocks: The gates of the named blocks.
        conditions: The named conditions by name.
        suspended: The suspended paths.
    """

    ambient: dict[str, Any] = field(default_factory=dict)
    audiences: AudienceProvider | None = None
    values: Mapping[str, ValueReader] = field(default_factory=dict)
    blocks: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    conditions: Mapping[str, Any] = field(default_factory=dict)
    suspended: Sequence[str] = ()


def suspended_by(part: Part, suspended: Sequence[str]) -> bool:
    """Whether one of the suspended paths covers the part, or the read model that owns it."""
    return any(
        covers(path, part.path, part.name)
        or (part.owner is not None and covers(path, part.owner_path or "", part.owner))
        for path in suspended
    )


async def decide(part: Part, environment: Environment) -> Decision:
    """Decide a part: a suspension first, before any gate; then every gate down the path must hold."""
    if suspended_by(part, environment.suspended):
        return Decision(DecisionKind.SUSPENDED)
    outcome, causes = await _Evaluation(environment).all(part.gates, ())
    kind = {
        Outcome.AVAILABLE: DecisionKind.AVAILABLE,
        Outcome.UNAVAILABLE: DecisionKind.UNAVAILABLE,
        Outcome.UNKNOWN: DecisionKind.UNKNOWN,
    }[outcome]
    return Decision(kind, tuple(causes))


async def _await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def _bool(holds: bool) -> Outcome:
    return Outcome.AVAILABLE if holds else Outcome.UNAVAILABLE


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _equal(a: Any, b: Any) -> bool:
    if _is_number(a) and _is_number(b):
        return bool(a == b)
    return type(a) is type(b) and bool(a == b)


def _order(a: Any, b: Any, holds: Callable[[Any, Any], bool]) -> Outcome:
    if (_is_number(a) and _is_number(b)) or (isinstance(a, str) and isinstance(b, str)):
        return _bool(holds(a, b))
    # A value that cannot be ordered against the operand cannot open the gate.
    return Outcome.UNKNOWN


def _compare(operator: str, value: Any, operands: list[Any]) -> Outcome:
    first = operands[0] if operands else ABSENT
    if operator == "isTrue":
        return _bool(value is True)
    if operator in ("equal", "notEqual", "greaterThan", "greaterThanOrEqual", "lessThan", "lessThanOrEqual") and (
        first is ABSENT
    ):
        return Outcome.UNKNOWN
    if operator == "equal":
        return _bool(_equal(value, first))
    if operator == "notEqual":
        return _bool(not _equal(value, first))
    if operator == "in":
        return _bool(any(_equal(value, o) for o in operands))
    if operator == "notIn":
        return _bool(not any(_equal(value, o) for o in operands))
    if operator == "greaterThan":
        return _order(value, first, lambda a, b: a > b)
    if operator == "greaterThanOrEqual":
        return _order(value, first, lambda a, b: a >= b)
    if operator == "lessThan":
        return _order(value, first, lambda a, b: a < b)
    if operator == "lessThanOrEqual":
        return _order(value, first, lambda a, b: a <= b)
    return Outcome.UNKNOWN


def _describe(condition: dict[str, Any]) -> str:
    kind = condition.get("kind")
    if kind == "compare":
        if condition.get("operator") == "isTrue":
            return str(condition.get("path"))
        operands = ", ".join(str(o) for o in condition.get("operands", []))
        return f"{condition.get('path')} {condition.get('operator')} {operands}"
    if kind == "named":
        return str(condition.get("name"))
    if kind in ("all", "any"):
        return f"{kind}(" + ", ".join(_describe(i) for i in condition.get("items", [])) + ")"
    return repr(condition)


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool, Mapping, list)):
        return value
    try:
        return encode(value)
    except Exception:  # noqa: BLE001
        return value


def _navigate(value: Any, segments: list[str]) -> Any:
    for segment in segments:
        if isinstance(value, Mapping):
            if segment in value:
                value = value[segment]
                continue
            lowered = segment.lower()
            match = next((v for k, v in value.items() if isinstance(k, str) and k.lower() == lowered), ABSENT)
            if match is ABSENT:
                return ABSENT
            value = match
        elif (
            value is not None
            and not isinstance(value, (str, int, float, bool, list))
            and (hasattr(value, snake(segment)) or hasattr(value, segment))
        ):
            value = getattr(value, snake(segment), getattr(value, segment, None))
        else:
            return ABSENT
    return ABSENT if value is None and segments else _plain(value)


class _Evaluation:
    def __init__(self, environment: Environment) -> None:
        self.environment = environment
        self.held: Any = None
        self.values: dict[str, Any] = {}

    async def audiences(self) -> Any:
        if self.held is None:
            if self.environment.audiences is None:
                self.held = frozenset()
            else:
                names = await self.environment.audiences()
                self.held = UNDECIDED if names is UNDECIDED or names is None else frozenset(names)
        return self.held

    async def read(self, path: str) -> Any:
        if path.startswith("$context."):
            path = path[len("$context.") :]
        head, *rest = path.split(".")
        ambient = self.environment.ambient
        if head in ambient:
            value = ambient[head]
        elif head in self.values:
            value = self.values[head]
        elif head in self.environment.values:
            try:
                value = await self.environment.values[head](ambient)
            except AvailabilityFailure:
                raise
            except Exception as error:  # noqa: BLE001
                raise AvailabilityFailure(f"The context value '{head}' could not be read") from error
            if value is None:
                value = ABSENT
            self.values[head] = value
        else:
            return ABSENT
        if value is ABSENT:
            return ABSENT
        return _navigate(value, rest)

    async def eval(self, expression: dict[str, Any], chain: tuple[str, ...]) -> tuple[Outcome, list[str]]:
        kind = expression.get("kind")
        if kind in ("for", "not"):
            audience = str(expression.get("audience"))
            cause = f"{kind} {audience}"
            held = await self.audiences()
            if held is UNDECIDED:
                return Outcome.UNKNOWN, [cause]
            holds = (audience in held) == (kind == "for")
            return (Outcome.AVAILABLE, []) if holds else (Outcome.UNAVAILABLE, [cause])
        if kind == "when":
            condition = expression.get("condition") or {}
            outcome = await self.condition(condition)
            return outcome, [] if outcome is Outcome.AVAILABLE else [f"when {_describe(condition)}"]
        if kind == "with":
            name = str(expression.get("block"))
            if name in chain:
                raise AvailabilityFailure("Blocks refer to each other: " + " -> ".join([*chain, name]))
            gate = self.environment.blocks.get(name)
            if gate is None:
                return Outcome.UNKNOWN, [f"with {name}"]
            return await self.eval(gate, (*chain, name))
        if kind == "all":
            return await self.all(expression.get("items", []), chain)
        if kind == "any":
            return await self.any(expression.get("items", []), chain)
        return Outcome.UNKNOWN, [repr(expression)]

    async def all(self, items: Sequence[dict[str, Any]], chain: tuple[str, ...]) -> tuple[Outcome, list[str]]:
        # Unavailable as soon as one is, otherwise unknown when any is. An empty `all` holds.
        outcome, causes = Outcome.AVAILABLE, []
        for item in items:
            result, item_causes = await self.eval(item, chain)
            if result is Outcome.UNAVAILABLE:
                return result, item_causes
            if result is Outcome.UNKNOWN:
                outcome = Outcome.UNKNOWN
                causes.extend(item_causes)
        return outcome, causes

    async def any(self, items: Sequence[dict[str, Any]], chain: tuple[str, ...]) -> tuple[Outcome, list[str]]:
        # Available as soon as one is, otherwise unknown when any is. An empty `any` holds nothing.
        outcome, causes = Outcome.UNAVAILABLE, []
        for item in items:
            result, item_causes = await self.eval(item, chain)
            if result is Outcome.AVAILABLE:
                return result, []
            if result is Outcome.UNKNOWN:
                outcome = Outcome.UNKNOWN
            causes.extend(item_causes)
        return outcome, causes

    async def condition(self, condition: dict[str, Any]) -> Outcome:
        kind = condition.get("kind")
        if kind in ("all", "any"):
            stop = Outcome.UNAVAILABLE if kind == "all" else Outcome.AVAILABLE
            outcome = Outcome.AVAILABLE if kind == "all" else Outcome.UNAVAILABLE
            for item in condition.get("items", []):
                result = await self.condition(item)
                if result is stop:
                    return stop
                if result is Outcome.UNKNOWN:
                    outcome = Outcome.UNKNOWN
            return outcome
        if kind == "compare":
            value = await self.read(str(condition.get("path", "")))
            if value is ABSENT:
                return Outcome.UNKNOWN
            return _compare(str(condition.get("operator")), value, list(condition.get("operands", [])))
        if kind == "named":
            named = self.environment.conditions.get(str(condition.get("name")))
            if named is None:
                return Outcome.UNKNOWN
            try:
                result = await _await(named.evaluate(self.read))
            except AvailabilityFailure:
                raise
            except Exception as error:  # noqa: BLE001
                raise AvailabilityFailure(f"The condition '{condition.get('name')}' failed") from error
            return result if isinstance(result, Outcome) else Outcome.UNKNOWN
        return Outcome.UNKNOWN
