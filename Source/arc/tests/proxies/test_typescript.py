# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import datetime as dt
import decimal
import enum
import uuid
from typing import Annotated, Any

import pytest
from pydantic import BaseModel, Field

from cratis_arc.proxies.render import render_enum
from cratis_arc.proxies.rules import rules_for
from cratis_arc.proxies.typescript import map_shape, relative_import
from cratis_arc.types import fields_of, shape_of

from .shop.orders.placing import Line, OrderId, Priority


class Mode(enum.StrEnum):
    READ_ONLY = "read-only"
    IT_S = "it's"


@pytest.mark.parametrize(
    ("annotation", "ts", "ctor", "imports"),
    [
        (str, "string", "String", []),
        (int, "number", "Number", []),
        (float, "number", "Number", []),
        (decimal.Decimal, "number", "Number", []),
        (bool, "boolean", "Boolean", []),
        (uuid.UUID, "Guid", "Guid", ["Guid"]),
        (dt.datetime, "Date", "Date", []),
        (dt.date, "DateOnly", "DateOnly", ["DateOnly"]),
        (dt.time, "TimeOnly", "TimeOnly", ["TimeOnly"]),
        (dt.timedelta, "TimeSpan", "TimeSpan", ["TimeSpan"]),
        (OrderId, "Guid", "Guid", ["Guid"]),
        (Priority, "Priority", "Number", ["Priority"]),
        (Mode, "Mode", "String", ["Mode"]),
        (Line, "Line", "Line", ["Line"]),
        (list[Line], "Line[]", "Line", ["Line"]),
        (list[list[int]], "number[][]", "Number", []),
        (dict[str, int], "Record<string, number>", "Object", []),
        (dict[str, list[uuid.UUID]], "Record<string, Guid[]>", "Object", ["Guid"]),
        (Any, "any", "Object", []),
        (int | None, "number", "Number", []),
    ],
)
def test_type_mapping(annotation: Any, ts: str, ctor: str, imports: list[str]) -> None:
    mapping = map_shape(shape_of(annotation))
    assert (mapping.ts, mapping.ctor, [i.name for i in mapping.imports]) == (ts, ctor, imports)


def test_fundamentals_types_import_from_the_package_and_models_from_their_file() -> None:
    assert map_shape(shape_of(dt.date)).imports[0].package == "@cratis/fundamentals"
    assert map_shape(shape_of(Line)).imports[0].target is Line


def test_list_mapping_is_enumerable() -> None:
    assert map_shape(shape_of(list[str])).enumerable
    assert not map_shape(shape_of(str)).enumerable


def test_enums_keep_numeric_and_string_values_with_camel_case_members() -> None:
    assert "    highPriority = 1,\n" in render_enum(Priority)
    rendered = render_enum(Mode)
    assert "    readOnly = 'read-only',\n" in rendered
    assert "    itS = 'it\\'s',\n" in rendered


def test_relative_imports() -> None:
    assert relative_import("Orders/Placing", "Orders/Placing", "Line") == "./Line"
    assert relative_import("Orders/Listing", "Orders/Placing", "Line") == "../Placing/Line"
    assert relative_import("", "Orders", "Line") == "./Orders/Line"
    assert relative_import("A/B", "", "Line") == "../../Line"


class Constrained(BaseModel):
    name: str = Field(min_length=2, max_length=5, pattern=r"^a/b$")
    optional_text: str | None = None
    count: int = Field(gt=0, le=10)
    ratio: float = Field(ge=0.5, lt=1.5)
    tags: list[str] = Field(default=[], min_length=1)
    plain: Annotated[int, Field(multiple_of=2)] = 2


def test_rules_from_pydantic_constraints() -> None:
    lines = [r.line().strip() for r in rules_for(fields_of(Constrained))]
    assert lines == [
        "this.ruleFor(c => c.name).notEmpty();",
        "this.ruleFor(c => c.name).minLength(2);",
        "this.ruleFor(c => c.name).maxLength(5);",
        "this.ruleFor(c => c.name).matches(/^a\\/b$/);",
        "this.ruleFor(c => c.count).greaterThan(0);",
        "this.ruleFor(c => c.count).lessThanOrEqual(10);",
        "this.ruleFor(c => c.ratio).greaterThanOrEqual(0.5);",
        "this.ruleFor(c => c.ratio).lessThan(1.5);",
    ]
