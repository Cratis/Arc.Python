# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Client-side validation rules generated from Pydantic field constraints.

Only constraints the matching ``@cratis/arc`` rule checks the same way are generated: lengths and patterns of
strings, bounds of numbers, and ``notEmpty`` for required strings. Anything else stays a server-side rule.
"""

from __future__ import annotations

import decimal
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..naming import camel
from ..types import FieldInfo, TypeShape

__all__ = ["Rule", "rules_for"]

_NUMERIC = {"gt": "greaterThan", "ge": "greaterThanOrEqual", "lt": "lessThan", "le": "lessThanOrEqual"}


@dataclass(frozen=True)
class Rule:
    """One fluent rule call: ``ruleFor(c => c.<property>).<name>(<arguments>)``."""

    property: str
    name: str
    arguments: str = ""

    def line(self) -> str:
        return f"        this.ruleFor(c => c.{self.property}).{self.name}({self.arguments});"


def _number(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value) if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, decimal.Decimal):
        return str(value) if value.is_finite() else None
    return None


def _regex(pattern: Any) -> str | None:
    text = pattern.pattern if isinstance(pattern, re.Pattern) else pattern
    if not isinstance(text, str) or not text:
        return None
    return "/" + re.sub(r"(?<!\\)/", r"\/", text) + "/"


def _rules(name: str, shape: TypeShape, required: bool, constraints: dict[str, Any]) -> list[Rule]:
    if shape.kind == "list":
        return []
    rules: list[Rule] = []
    if shape.kind == "string":
        if required:
            rules.append(Rule(name, "notEmpty"))
        for key, rule in (("min_length", "minLength"), ("max_length", "maxLength")):
            value = constraints.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                rules.append(Rule(name, rule, str(value)))
        pattern = _regex(constraints.get("pattern"))
        if pattern is not None:
            rules.append(Rule(name, "matches", pattern))
    elif shape.kind in ("integer", "number"):
        for key, rule in _NUMERIC.items():
            value = _number(constraints.get(key))
            if value is not None:
                rules.append(Rule(name, rule, value))
    return rules


def rules_for(fields: Iterable[FieldInfo]) -> list[Rule]:
    """The client rules of a command's fields or a query's parameters, in declaration order."""
    rules: list[Rule] = []
    for f in fields:
        rules.extend(_rules(camel(f.name), f.shape, f.required, f.constraints))
    return rules
