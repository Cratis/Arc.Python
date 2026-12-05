# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The Arc wire format: camelCase JSON, ISO-8601 dates and UUID strings."""

from __future__ import annotations

import dataclasses
import datetime as dt
import decimal
import enum
import json
import re
import types
import uuid
from collections.abc import Mapping
from typing import Annotated, Any, Union, get_args, get_origin, get_type_hints

from .concepts import is_concept
from .naming import camel, snake

__all__ = ["bind", "decode_keys", "dumps", "encode", "parse_timespan"]


def encode(value: Any) -> Any:
    """Convert a Python value to its JSON-compatible wire form.

    Pydantic models and dataclasses become objects with camelCase keys; concepts become the value they wrap;
    enums their value; dates ISO-8601 (UTC datetimes end in ``Z``); UUIDs strings.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, enum.Enum):
        return encode(value.value)
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None and value.utcoffset() == dt.timedelta(0):
            return value.replace(tzinfo=None).isoformat() + "Z"
        return value.isoformat()
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return _duration(value)
    if is_concept(type(value)):
        return encode(value.value)
    if hasattr(value, "model_dump") and hasattr(type(value), "model_fields"):
        return {camel(name): encode(getattr(value, name)) for name in type(value).model_fields}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {camel(f.name): encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(encode(k)) if not isinstance(k, str) else k: encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [encode(v) for v in value]
    if isinstance(value, bytes):
        import base64

        return base64.b64encode(value).decode("ascii")
    if hasattr(value, "__dict__"):
        return {camel(k): encode(v) for k, v in vars(value).items() if not k.startswith("_")}
    return str(value)


def _duration(value: dt.timedelta) -> str:
    total = value.total_seconds()
    sign = "-" if total < 0 else ""
    total = abs(total)
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    days, hours = divmod(int(hours), 24)
    fraction = f"{seconds:09.6f}".rstrip("0").rstrip(".")
    head = f"{days}." if days else ""
    return f"{sign}{head}{hours:02d}:{int(minutes):02d}:{fraction if '.' in fraction else f'{int(seconds):02d}'}"


def dumps(value: Any) -> bytes:
    """Encode and serialize ``value`` as compact UTF-8 JSON."""
    return json.dumps(encode(value), separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def decode_keys(payload: Any, field_names: list[str]) -> Any:
    """Map camelCase (or any-cased) keys of a JSON object onto declared snake_case field names.

    Keys are matched case-insensitively against the field name, its camelCase form and its snake_case form.
    Unknown keys are dropped, as the Arc contract requires.
    """
    if not isinstance(payload, dict):
        return payload
    lookup: dict[str, str] = {}
    for name in field_names:
        for variant in (name, camel(name), snake(name)):
            lookup[variant.lower()] = name
    result: dict[str, Any] = {}
    for key, value in payload.items():
        target = lookup.get(str(key).lower())
        if target is None:
            target = lookup.get(snake(str(key)).lower())
        if target is not None and target not in result:
            result[target] = value
    return result


_TIMESPAN = re.compile(
    r"^(?P<sign>-)?(?:(?P<days>\d+)\.)?(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})(?:\.(?P<f>\d{1,7}))?$"
)


def parse_timespan(value: str) -> dt.timedelta | None:
    """Parse .NET ``TimeSpan`` text (``[-][d.]hh:mm:ss[.fffffff]``), as ``@cratis/fundamentals`` sends it."""
    match = _TIMESPAN.match(value.strip())
    if match is None:
        return None
    fraction = (match["f"] or "0").ljust(7, "0")
    result = dt.timedelta(
        days=int(match["days"] or 0),
        hours=int(match["h"]),
        minutes=int(match["m"]),
        seconds=int(match["s"]),
        microseconds=int(fraction) / 10,
    )
    return -result if match["sign"] else result


def bind(annotation: Any, payload: Any) -> Any:
    """Prepare a wire payload for validation against ``annotation``.

    Object keys of models and dataclasses, at any depth, are matched to field names as :func:`decode_keys` does,
    and ``TimeSpan`` text becomes a ``timedelta``. Everything else is left for Pydantic to validate.
    """
    if payload is None:
        return None
    origin = get_origin(annotation)
    if origin is Annotated:
        return bind(get_args(annotation)[0], payload)
    if origin in (Union, types.UnionType):
        candidates = [a for a in get_args(annotation) if a is not type(None)]
        return bind(candidates[0], payload) if len(candidates) == 1 else payload
    if annotation is dt.timedelta and isinstance(payload, str):
        parsed = parse_timespan(payload)
        return parsed if parsed is not None else payload
    if origin in (list, tuple, set, frozenset) and isinstance(payload, list):
        arguments = get_args(annotation)
        element = arguments[0] if arguments else Any
        return [bind(element, item) for item in payload]
    if origin in (dict, Mapping) and isinstance(payload, dict):
        arguments = get_args(annotation)
        value_type = arguments[1] if len(arguments) > 1 else Any
        return {key: bind(value_type, item) for key, item in payload.items()}
    if isinstance(annotation, type) and isinstance(payload, dict):
        hints = _field_hints(annotation)
        if hints is not None:
            decoded = decode_keys(payload, list(hints))
            return {name: bind(hints[name], value) for name, value in decoded.items()}
    return payload


def _field_hints(cls: type) -> dict[str, Any] | None:
    fields = getattr(cls, "model_fields", None)
    if isinstance(fields, dict):
        return {name: info.annotation for name, info in fields.items()}
    if dataclasses.is_dataclass(cls) and not is_concept(cls):
        try:
            hints = get_type_hints(cls, include_extras=True)
        except Exception:  # noqa: BLE001
            hints = {}
        return {f.name: hints.get(f.name, Any) for f in dataclasses.fields(cls)}
    return None
