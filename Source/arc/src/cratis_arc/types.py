# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Type analysis: turns Python annotations into the shapes introspection, binding and proxies agree on."""

from __future__ import annotations

import dataclasses
import datetime as dt
import decimal
import enum
import inspect
import types
import typing
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Union, get_args, get_origin

from .concepts import concept_primitive, is_concept

__all__ = ["FieldInfo", "TypeShape", "fields_of", "is_model", "is_value_type", "shape_of"]

Kind = Literal[
    "string",
    "integer",
    "number",
    "boolean",
    "uuid",
    "date",
    "datetime",
    "time",
    "duration",
    "any",
    "enum",
    "list",
    "map",
    "model",
]

_PRIMITIVES: dict[Any, Kind] = {
    str: "string",
    int: "integer",
    float: "number",
    decimal.Decimal: "number",
    bool: "boolean",
    uuid.UUID: "uuid",
    dt.date: "date",
    dt.datetime: "datetime",
    dt.time: "time",
    dt.timedelta: "duration",
    bytes: "string",
    Any: "any",
    object: "any",
}


@dataclass(frozen=True)
class TypeShape:
    """The shape of an annotated type."""

    kind: Kind
    nullable: bool = False
    element: TypeShape | None = None
    type: Any = None  # the model, enum or concept class
    concept: type | None = None

    @property
    def is_enumerable(self) -> bool:
        return self.kind == "list"

    @property
    def leaf(self) -> TypeShape:
        """The element shape of a list, or the shape itself."""
        return self.element.leaf if self.kind == "list" and self.element is not None else self

    def json_schema(self) -> dict[str, Any]:
        """A JSON schema of the shape, the way Arc's introspection reports it."""
        schema: dict[str, Any]
        if self.kind in ("string", "boolean", "integer", "number"):
            schema = {"type": self.kind}
        elif self.kind == "uuid":
            schema = {"type": "string", "format": "uuid"}
        elif self.kind == "date":
            schema = {"type": "string", "format": "date"}
        elif self.kind == "datetime":
            schema = {"type": "string", "format": "date-time"}
        elif self.kind == "time":
            schema = {"type": "string", "format": "time"}
        elif self.kind == "duration":
            schema = {"type": "string", "format": "duration"}
        elif self.kind == "enum":
            values = [m.value for m in self.type]
            schema = {"type": "integer" if all(isinstance(v, int) for v in values) else "string", "enum": values}
        elif self.kind == "list":
            schema = {"type": "array", "items": self.element.json_schema() if self.element else {}}
        elif self.kind == "map":
            schema = {"type": "object"}
        elif self.kind == "model":
            schema = object_schema(fields_of(self.type))
        else:
            schema = {}
        return schema


@dataclass(frozen=True)
class FieldInfo:
    """One field of a command, read model or nested type."""

    name: str
    shape: TypeShape
    required: bool
    annotation: Any = None
    constraints: dict[str, Any] = field(default_factory=dict)
    description: str | None = None
    is_key: bool = False


def _unwrap_annotated(annotation: Any) -> tuple[Any, tuple[Any, ...]]:
    if get_origin(annotation) is typing.Annotated:
        args = get_args(annotation)
        return args[0], tuple(args[1:])
    return annotation, ()


def shape_of(annotation: Any) -> TypeShape:
    """The :class:`TypeShape` of a type annotation."""
    annotation, _ = _unwrap_annotated(annotation)
    nullable = False
    origin = get_origin(annotation)
    if origin is Union or origin is types.UnionType:
        args = [a for a in get_args(annotation) if a is not type(None)]
        nullable = len(args) != len(get_args(annotation))
        if len(args) == 1:
            inner = shape_of(args[0])
            return dataclasses.replace(inner, nullable=nullable or inner.nullable)
        return TypeShape("any", nullable=nullable)

    if annotation is None or annotation is type(None):
        return TypeShape("any", nullable=True)
    if annotation in _PRIMITIVES:
        return TypeShape(_PRIMITIVES[annotation])
    if isinstance(annotation, typing.TypeVar):
        return TypeShape("any")
    if is_concept(annotation):
        inner = shape_of(concept_primitive(annotation))
        return dataclasses.replace(inner, concept=annotation)
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return TypeShape("enum", type=annotation)
    if isinstance(annotation, type) and issubclass(annotation, bool):
        return TypeShape("boolean")
    for primitive, kind in _PRIMITIVES.items():
        if isinstance(annotation, type) and isinstance(primitive, type) and issubclass(annotation, primitive):
            if primitive in (object,):
                continue
            return TypeShape(kind)

    if origin is not None:
        type_args: tuple[Any, ...] = get_args(annotation)
        if origin in (list, set, frozenset, tuple, Sequence, Iterable, list, AsyncIterator) or (
            isinstance(origin, type) and issubclass(origin, (list, set, frozenset, tuple))
        ):
            element = shape_of(type_args[0]) if type_args else TypeShape("any")
            return TypeShape("list", element=element)
        if origin in (dict, Mapping) or (isinstance(origin, type) and issubclass(origin, dict)):
            value = shape_of(type_args[1]) if len(type_args) > 1 else TypeShape("any")
            return TypeShape("map", element=value)
        if origin is Literal:
            return TypeShape("string")
        # generic wrappers such as Observable[T] are unwrapped by the caller
        return TypeShape("any")

    if is_model(annotation):
        return TypeShape("model", type=annotation)
    if annotation in (list, set, tuple):
        return TypeShape("list", element=TypeShape("any"))
    if annotation is dict:
        return TypeShape("map", element=TypeShape("any"))
    return TypeShape("any")


def is_model(cls: Any) -> bool:
    """Whether ``cls`` is a structured type: a Pydantic model, a dataclass or an attrs-free plain class with hints."""
    if not isinstance(cls, type) or is_concept(cls):
        return False
    if dataclasses.is_dataclass(cls):
        return True
    try:
        from pydantic import BaseModel

        if issubclass(cls, BaseModel):
            return True
    except ImportError:  # pragma: no cover
        pass
    return False


def is_value_type(annotation: Any) -> bool:
    """Whether an annotation is a value an HTTP caller can send as a query argument."""
    try:
        shape = shape_of(annotation)
    except Exception:  # noqa: BLE001
        return False
    leaf = shape.leaf
    return leaf.kind not in ("model", "any", "map")


def _constraints_from_metadata(metadata: Iterable[Any]) -> dict[str, Any]:
    constraints: dict[str, Any] = {}
    for item in metadata:
        for name in ("min_length", "max_length", "gt", "ge", "lt", "le", "pattern", "multiple_of"):
            value = getattr(item, name, None)
            if value is not None:
                constraints[name] = value
    return constraints


def fields_of(cls: type) -> list[FieldInfo]:
    """The fields of a Pydantic model or a dataclass, in declaration order."""
    try:
        from pydantic import BaseModel
    except ImportError:  # pragma: no cover
        BaseModel = None  # type: ignore[assignment,misc]  # noqa: N806

    result: list[FieldInfo] = []
    if BaseModel is not None and isinstance(cls, type) and issubclass(cls, BaseModel):
        hints = _hints(cls)
        for name, info in cls.model_fields.items():
            annotation = hints.get(name, info.annotation)
            constraints = _constraints_from_metadata(info.metadata)
            shape = shape_of(annotation)
            extra = info.json_schema_extra if isinstance(info.json_schema_extra, dict) else {}
            result.append(
                FieldInfo(
                    name=name,
                    shape=shape,
                    required=info.is_required() and not shape.nullable,
                    annotation=annotation,
                    constraints=constraints,
                    description=info.description,
                    is_key=bool(extra.get("key")),
                )
            )
        return result

    if dataclasses.is_dataclass(cls):
        hints = _hints(cls)
        for f in dataclasses.fields(cls):
            annotation = hints.get(f.name, f.type)
            base, metadata = _unwrap_annotated(annotation)
            shape = shape_of(annotation)
            has_default = f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING
            result.append(
                FieldInfo(
                    name=f.name,
                    shape=shape,
                    required=not has_default and not shape.nullable,
                    annotation=base,
                    constraints=_constraints_from_metadata(metadata),
                    is_key=bool(f.metadata.get("key")),
                )
            )
    return result


def _hints(cls: type) -> dict[str, Any]:
    try:
        return typing.get_type_hints(cls, include_extras=True)
    except Exception:  # noqa: BLE001
        return {k: v for k, v in getattr(cls, "__annotations__", {}).items()}


def object_schema(fields: list[FieldInfo]) -> dict[str, Any]:
    """The JSON object schema of a list of fields, with camelCase property names."""
    from .naming import camel

    return {
        "type": "object",
        "properties": {camel(f.name): f.shape.json_schema() for f in fields},
        "required": [camel(f.name) for f in fields if f.required],
    }


def resolved_signature(function: Any) -> tuple[inspect.Signature, dict[str, Any]]:
    """The signature of ``function`` with its annotations resolved."""
    signature = inspect.signature(function)
    # For a class, the parameters are those of __init__, not the class's own (field) annotations.
    target = function.__init__ if isinstance(function, type) else function  # type: ignore[misc]
    try:
        hints = typing.get_type_hints(target, include_extras=True)
    except Exception:  # noqa: BLE001
        hints = {}
    return signature, hints
