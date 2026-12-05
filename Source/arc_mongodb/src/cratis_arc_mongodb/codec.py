# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Converts between documents (Pydantic models and dataclasses) and what MongoDB stores.

These are the storage conventions Arc on .NET uses, so a database written by one can be read by the other:

| Python | Stored as |
| --- | --- |
| ``str``, ``int``, ``float``, ``bool`` | the same |
| ``uuid.UUID`` | binary subtype 4 (the standard UUID representation) |
| ``datetime`` | a UTC date time, to the millisecond; a naive value is taken to be UTC |
| ``date`` | a UTC date time at noon of the day |
| ``time`` | a UTC date time on 1970-01-01 |
| ``timedelta`` | the .NET ``TimeSpan`` text, ``[-][d.]hh:mm:ss[.fffffff]`` |
| ``Decimal`` | ``Decimal128`` |
| an ``Enum`` | its value |
| a concept | the primitive it wraps |
| a model or dataclass | an embedded document, named by the policy |
| ``list``, ``tuple``, ``set`` | an array, never ``None`` when read |

The id field is stored as ``_id``. Members a type does not declare are ignored when reading.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import decimal
import enum
import re
import types
import typing
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar, get_args, get_origin

from bson import Binary, Decimal128, ObjectId
from bson.binary import UuidRepresentation
from cratis_arc.concepts import concept_primitive, is_concept
from cratis_arc.naming import camel
from cratis_arc.results import SortDirection
from pydantic import TypeAdapter

from .naming import NamingPolicy

__all__ = [
    "SortSpec",
    "StoredField",
    "collection_name",
    "document",
    "format_timespan",
    "from_document",
    "id_field",
    "parse_timespan",
    "stored_fields",
    "stored_path",
    "to_bson",
    "to_document",
    "translate_filter",
    "translate_sort",
    "translate_update",
]

T = TypeVar("T")
C = TypeVar("C", bound=type)

SortSpec = str | Sequence[str] | Sequence[tuple[str, Any]] | Mapping[str, Any]
"""A sort: ``"name"``, ``"-name"`` (descending), ``[("name", 1), ("born", -1)]`` or ``{"name": "desc"}``."""

_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)


def document(*, collection: str | None = None, id: str = "id") -> Callable[[C], C]:  # noqa: A002
    """Say what the conventions cannot: the collection name and the id field of a document type.

    >>> @document(collection="writers", id="author_id")
    ... @dataclass
    ... class Author:
    ...     author_id: str
    """

    def decorate(cls: C) -> C:
        cls.__arc_mongodb__ = {"collection": collection, "id": id}  # type: ignore[attr-defined]
        return cls

    return decorate


def _options(document_type: type) -> dict[str, Any]:
    return getattr(document_type, "__arc_mongodb__", None) or {"collection": None, "id": "id"}


def collection_name(document_type: type, policy: NamingPolicy) -> str:
    """The collection of a document type: declared with :func:`document`, else named by the policy."""
    return _options(document_type)["collection"] or policy.collection_name(document_type)


def id_field(document_type: type) -> str:
    """The Python name of the field stored as ``_id``."""
    return str(_options(document_type)["id"])


@dataclass(frozen=True)
class StoredField:
    """A field of a document type: its Python name, its stored key and its annotation."""

    name: str
    key: str
    annotation: Any


def _is_document_type(annotation: Any) -> bool:
    if not isinstance(annotation, type) or is_concept(annotation):
        return False
    return hasattr(annotation, "model_fields") or dataclasses.is_dataclass(annotation)


_fields_cache: dict[tuple[type, int], list[StoredField]] = {}


def stored_fields(document_type: type, policy: NamingPolicy) -> list[StoredField]:
    """The stored fields of a Pydantic model or dataclass, in declaration order."""
    key = (document_type, id(policy))
    cached = _fields_cache.get(key)
    if cached is not None:
        return cached
    if hasattr(document_type, "model_fields"):
        declared = [(name, info.annotation) for name, info in document_type.model_fields.items()]
    elif dataclasses.is_dataclass(document_type):
        hints = typing.get_type_hints(document_type)
        declared = [(f.name, hints.get(f.name, Any)) for f in dataclasses.fields(document_type)]
    else:
        raise TypeError(f"'{document_type.__qualname__}' is not a Pydantic model or a dataclass")
    identifier = id_field(document_type)
    fields = [
        StoredField(name, "_id" if name == identifier else policy.property_name(name), annotation)
        for name, annotation in declared
    ]
    _fields_cache[key] = fields
    return fields


# -- Writing -------------------------------------------------------------------------------------------------------


def to_document(instance: Any, policy: NamingPolicy) -> dict[str, Any]:
    """The document to store for a model or dataclass instance."""
    return {f.key: to_bson(getattr(instance, f.name), policy) for f in stored_fields(type(instance), policy)}


def to_bson(value: Any, policy: NamingPolicy) -> Any:
    """Convert a Python value to the value MongoDB stores, following the conventions of this module."""
    if value is None or isinstance(value, (bool, int, float, str, bytes, Binary, ObjectId, Decimal128)):
        return value
    if isinstance(value, uuid.UUID):
        return Binary.from_uuid(value, UuidRepresentation.STANDARD)
    if isinstance(value, enum.Enum):
        return to_bson(value.value, policy)
    if is_concept(type(value)):
        return to_bson(value.value, policy)
    if isinstance(value, dt.datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=dt.UTC)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day, 12, tzinfo=dt.UTC)
    if isinstance(value, dt.time):
        return _EPOCH.replace(hour=value.hour, minute=value.minute, second=value.second, microsecond=value.microsecond)
    if isinstance(value, dt.timedelta):
        return format_timespan(value)
    if isinstance(value, decimal.Decimal):
        return Decimal128(value)
    if _is_document_type(type(value)):
        return to_document(value, policy)
    if isinstance(value, Mapping):
        return {str(to_bson(k, policy)) if not isinstance(k, str) else k: to_bson(v, policy) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_bson(v, policy) for v in value]
    return value


def format_timespan(value: dt.timedelta) -> str:
    """A ``timedelta`` as the .NET ``TimeSpan`` constant format: ``[-][d.]hh:mm:ss[.fffffff]``."""
    ticks = (value.days * 86_400 + value.seconds) * 10_000_000 + value.microseconds * 10
    sign = "-" if ticks < 0 else ""
    ticks = abs(ticks)
    seconds, fraction = divmod(ticks, 10_000_000)
    minutes, second = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    days, hour = divmod(hours, 24)
    text = f"{sign}{f'{days}.' if days else ''}{hour:02d}:{minute:02d}:{second:02d}"
    return text + (f".{fraction:07d}" if fraction else "")


_TIMESPAN = re.compile(r"^(-)?(?:(\d+)\.)?(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d{1,7}))?$")


def parse_timespan(text: str) -> dt.timedelta:
    """Read the .NET ``TimeSpan`` constant format."""
    match = _TIMESPAN.match(text.strip())
    if match is None:
        raise ValueError(f"'{text}' is not a TimeSpan")
    negative, days, hours, minutes, seconds, fraction = match.groups()
    microseconds = int((fraction or "0").ljust(7, "0")) // 10
    value = dt.timedelta(
        days=int(days or 0), hours=int(hours), minutes=int(minutes), seconds=int(seconds), microseconds=microseconds
    )
    return -value if negative else value


# -- Reading -------------------------------------------------------------------------------------------------------

_adapters: dict[Any, TypeAdapter[Any]] = {}


def from_document(document_type: type[T], stored: Mapping[str, Any], policy: NamingPolicy) -> T:
    """Read a stored document as an instance of ``document_type``."""
    data = _decode(document_type, stored, policy)
    if hasattr(document_type, "model_validate"):
        return document_type.model_validate(data)  # type: ignore[attr-defined,no-any-return]
    adapter = _adapters.get(document_type)
    if adapter is None:
        adapter = _adapters[document_type] = TypeAdapter(document_type)
    return adapter.validate_python(data)  # type: ignore[no-any-return]


_SEQUENCES = (list, tuple, set, frozenset, Sequence, Iterable, typing.List)  # noqa: UP006


def _is_sequence(annotation: Any) -> bool:
    return get_origin(annotation) in _SEQUENCES or annotation in (list, tuple, set, frozenset)


def _decode(annotation: Any, value: Any, policy: NamingPolicy) -> Any:
    origin = get_origin(annotation)
    if origin is typing.Annotated:
        return _decode(get_args(annotation)[0], value, policy)
    if origin in (typing.Union, types.UnionType):
        options = [a for a in get_args(annotation) if a is not type(None)]
        if value is None:
            return None
        return _decode(options[0], value, policy) if len(options) == 1 else _plain(value)
    if origin in _SEQUENCES or annotation in (list, tuple, set, frozenset):
        if value is None:
            return []
        arguments = [a for a in get_args(annotation) if a is not Ellipsis]
        item = arguments[0] if len(arguments) == 1 else Any
        return [_decode(item, v, policy) for v in value] if isinstance(value, list) else _plain(value)
    if value is None:
        return None
    if origin in (dict, Mapping) and isinstance(value, Mapping):
        arguments = get_args(annotation)
        item = arguments[1] if len(arguments) == 2 else Any
        return {k: _decode(item, v, policy) for k, v in value.items()}
    if isinstance(annotation, type):
        if is_concept(annotation):
            return _decode(concept_primitive(annotation), value, policy)
        if _is_document_type(annotation) and isinstance(value, Mapping):
            return {
                f.name: _decode(f.annotation, value.get(f.key), policy)
                for f in stored_fields(annotation, policy)
                if f.key in value or _is_sequence(f.annotation)
            }
        if issubclass(annotation, dt.datetime):
            return value
        if issubclass(annotation, dt.date) and isinstance(value, dt.datetime):
            return value.date()
        if issubclass(annotation, dt.time) and isinstance(value, dt.datetime):
            return value.time()
        if issubclass(annotation, dt.timedelta) and isinstance(value, str):
            return parse_timespan(value)
        if annotation is str and isinstance(value, (ObjectId, Binary)):
            return str(_plain(value))
    return _plain(value)


def _plain(value: Any) -> Any:
    if isinstance(value, Binary) and value.subtype == 4:
        return value.as_uuid(UuidRepresentation.STANDARD)
    if isinstance(value, Decimal128):
        return value.to_decimal()
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


# -- Filters, sorts and updates ------------------------------------------------------------------------------------


def _field_for(document_type: type, name: str, policy: NamingPolicy) -> StoredField | None:
    wanted = name.lower()
    for field in stored_fields(document_type, policy):
        if wanted in (field.name.lower(), camel(field.name).lower(), field.key.lower()):
            return field
    return None


def stored_path(document_type: type, path: str, policy: NamingPolicy) -> str:
    """The stored path of a (dotted) field path given by Python or wire names. Unknown segments pass through."""
    segments: list[str] = []
    current: Any = document_type
    for segment in path.split("."):
        field = _field_for(current, segment, policy) if _is_document_type(current) else None
        if field is None:
            segments.append(segment)
            current = None
            continue
        segments.append(field.key)
        current = _element_type(field.annotation)
    return ".".join(segments)


def _element_type(annotation: Any) -> Any:
    origin = get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        options = [a for a in get_args(annotation) if a is not type(None)]
        return _element_type(options[0]) if len(options) == 1 else None
    if origin in _SEQUENCES:
        arguments = get_args(annotation)
        return _element_type(arguments[0]) if arguments else None
    return annotation


def translate_filter(document_type: type, query: Mapping[str, Any] | None, policy: NamingPolicy) -> dict[str, Any]:
    """Translate a filter written with Python (or wire) field names and Python values to what is stored.

    Field names take their stored names (``id`` is ``_id``); values are converted as they are stored, inside
    operators too (``{"born": {"$gt": date(1900, 1, 1)}}``). ``$and``, ``$or`` and ``$nor`` are translated
    clause by clause; other keys starting with ``$`` and names the type does not declare pass through as raw
    MongoDB.
    """
    if not query:
        return {}
    translated: dict[str, Any] = {}
    for key, value in query.items():
        if key in ("$and", "$or", "$nor"):
            translated[key] = [translate_filter(document_type, clause, policy) for clause in value]
        elif key.startswith("$"):
            translated[key] = value
        else:
            translated[stored_path(document_type, key, policy)] = to_bson(value, policy)
    return translated


def _direction(direction: Any) -> int:
    if isinstance(direction, SortDirection):
        return -1 if direction == SortDirection.DESCENDING else 1
    if isinstance(direction, str):
        lowered = direction.lower()
        if lowered in ("asc", "ascending"):
            return 1
        if lowered in ("desc", "descending"):
            return -1
        raise ValueError(f"'{direction}' is not a sort direction")
    return -1 if int(direction) < 0 else 1


def translate_sort(document_type: type, sort: SortSpec | None, policy: NamingPolicy) -> list[tuple[str, int]]:
    """Translate a sort to stored paths and ``1``/``-1`` directions."""
    if not sort:
        return []
    entries: list[tuple[str, Any]]
    if isinstance(sort, str):
        entries = [(sort, 1)]
    elif isinstance(sort, Mapping):
        entries = list(sort.items())
    else:
        entries = [(item, 1) if isinstance(item, str) else (item[0], item[1]) for item in sort]
    result: list[tuple[str, int]] = []
    for field, direction in entries:
        if field.startswith("-"):
            field, direction = field[1:], -1
        result.append((stored_path(document_type, field, policy), _direction(direction)))
    return result


def translate_update(document_type: type, update: Mapping[str, Any], policy: NamingPolicy) -> dict[str, Any]:
    """Translate update operators (``{"$set": {"name": "Ada"}, "$inc": {"books": 1}}``) to stored names and values."""
    translated: dict[str, Any] = {}
    for operator, fields in update.items():
        if not operator.startswith("$"):
            raise ValueError(f"'{operator}' is not an update operator; use replace() to store a whole document")
        if isinstance(fields, Mapping):
            translated[operator] = {
                stored_path(document_type, name, policy): to_bson(value, policy) for name, value in fields.items()
            }
        else:
            translated[operator] = fields
    return translated
