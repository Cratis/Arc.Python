# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Concepts: domain value types that travel as the primitive they wrap.

The Python counterpart of .NET's ``ConceptAs<T>``, with the same shape as the Chronicle for Python client's
``@concept``, so one type works in both::

    @concept
    @dataclass(frozen=True)
    class AuthorId:
        value: UUID

An ``AuthorId`` is a UUID string on the wire, in JSON schemas and in generated TypeScript (``Guid``). It can be
used as a field of a Pydantic command or read model.
"""

from __future__ import annotations

import dataclasses
from typing import Any, TypeVar, get_type_hints

__all__ = ["concept", "concept_primitive", "is_concept"]

C = TypeVar("C", bound=type)


def concept(cls: C) -> C:
    """Mark a dataclass with exactly one field named ``value`` as a concept."""
    if not dataclasses.is_dataclass(cls):
        raise TypeError(f"'{cls.__qualname__}' must be a dataclass to be a concept")
    fields = dataclasses.fields(cls)
    if len(fields) != 1 or fields[0].name != "value":
        raise TypeError(f"'{cls.__qualname__}' must have exactly one field, named 'value', to be a concept")
    primitive = get_type_hints(cls)["value"]
    cls.__concept__ = primitive  # type: ignore[attr-defined]
    _attach_pydantic_schema(cls, primitive)
    return cls


def is_concept(cls: object) -> bool:
    """Whether ``cls`` is a concept (declared with this decorator or Chronicle's)."""
    return isinstance(cls, type) and hasattr(cls, "__concept__")


def concept_primitive(cls: type) -> Any:
    """The primitive type a concept wraps."""
    return cls.__concept__  # type: ignore[attr-defined]


def _attach_pydantic_schema(cls: type, primitive: Any) -> None:
    def __get_pydantic_core_schema__(source: Any, handler: Any) -> Any:  # noqa: N807
        from pydantic_core import core_schema

        inner = handler.generate_schema(primitive)

        def to_concept(value: Any) -> Any:
            if isinstance(value, cls):
                return value
            return cls(value)

        def from_input(value: Any) -> Any:
            if isinstance(value, cls):
                return value.value  # type: ignore[attr-defined]
            if isinstance(value, dict) and set(value) == {"value"}:
                value = value["value"]
            return value

        return core_schema.no_info_before_validator_function(
            from_input,
            core_schema.no_info_after_validator_function(to_concept, inner),
            serialization=core_schema.plain_serializer_function_ser_schema(
                lambda v: v.value if isinstance(v, cls) else v,  # type: ignore[attr-defined]
                when_used="always",
            ),
        )

    def __get_pydantic_json_schema__(core: Any, handler: Any) -> Any:  # noqa: N807
        from pydantic import TypeAdapter

        return TypeAdapter(primitive).json_schema()

    cls.__get_pydantic_core_schema__ = classmethod(lambda c, s, h: __get_pydantic_core_schema__(s, h))  # type: ignore[attr-defined]
    cls.__get_pydantic_json_schema__ = classmethod(lambda c, s, h: __get_pydantic_json_schema__(s, h))  # type: ignore[attr-defined]
    if not hasattr(cls, "__str__") or cls.__str__ is object.__str__ or dataclasses.is_dataclass(cls):

        def __str__(self: Any) -> str:  # noqa: N807
            return str(self.value)

        cls.__str__ = __str__  # type: ignore[assignment,method-assign]
