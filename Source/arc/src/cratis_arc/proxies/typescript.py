# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Maps type shapes to TypeScript types, runtime constructors and imports, and lays generated files out on disk."""

from __future__ import annotations

import enum
import inspect
import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..artifacts import module_of
from ..naming import namespace_segments
from ..types import TypeShape, fields_of

__all__ = ["Import", "Layout", "TsType", "enum_is_numeric", "map_shape", "reachable_types", "type_name"]

FUNDAMENTALS = "@cratis/fundamentals"

_SEGMENT = re.compile(r"^[A-Za-z0-9_$-]+$")
_IDENTIFIER = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


class ProxyGenerationError(Exception):
    """Proxies could not be generated: an unsafe name, a collision, or a hand-written file in the way."""


@dataclass(frozen=True, order=True)
class Import:
    """A named import: from a package (``@cratis/fundamentals``) or from the generated file of a Python type."""

    name: str
    package: str = ""
    target: Any = field(default=None, compare=False)


@dataclass(frozen=True)
class TsType:
    """The TypeScript of a shape: the element type, its runtime constructor, and the list dimensions."""

    type: str
    ctor: str
    imports: tuple[Import, ...] = ()
    dimensions: int = 0

    @property
    def enumerable(self) -> bool:
        return self.dimensions > 0

    @property
    def ts(self) -> str:
        """The full TypeScript type, with one ``[]`` per list dimension."""
        return self.type + "[]" * self.dimensions


_SCALARS: dict[str, tuple[str, str, str]] = {
    "string": ("string", "String", ""),
    "integer": ("number", "Number", ""),
    "number": ("number", "Number", ""),
    "boolean": ("boolean", "Boolean", ""),
    "uuid": ("Guid", "Guid", FUNDAMENTALS),
    "date": ("DateOnly", "DateOnly", FUNDAMENTALS),
    "datetime": ("Date", "Date", ""),
    "time": ("TimeOnly", "TimeOnly", FUNDAMENTALS),
    "duration": ("TimeSpan", "TimeSpan", FUNDAMENTALS),
    "any": ("any", "Object", ""),
}


def type_name(cls: type) -> str:
    """The TypeScript name of a generated model or enum."""
    name = cls.__name__
    if not _IDENTIFIER.match(name):
        raise ProxyGenerationError(f"'{cls.__qualname__}' is not a valid TypeScript name")
    return name


def enum_is_numeric(cls: type[enum.Enum]) -> bool:
    """Whether every member of an enum has an integer value (it travels as a number)."""
    return all(isinstance(m.value, int) and not isinstance(m.value, bool) for m in cls)


def map_shape(shape: TypeShape) -> TsType:
    """The TypeScript mapping of a shape. Concepts map to the primitive they wrap; nullability is left to callers."""
    if shape.kind == "list":
        inner = map_shape(shape.element or TypeShape("any"))
        return TsType(inner.type, inner.ctor, inner.imports, inner.dimensions + 1)
    if shape.kind == "map":
        value = map_shape(shape.element or TypeShape("any"))
        return TsType(f"Record<string, {value.ts}>", "Object", value.imports)
    if shape.kind == "enum":
        name = type_name(shape.type)
        return TsType(name, "Number" if enum_is_numeric(shape.type) else "String", (Import(name, target=shape.type),))
    if shape.kind == "model":
        name = type_name(shape.type)
        return TsType(name, name, (Import(name, target=shape.type),))
    ts, ctor, package = _SCALARS[shape.kind]
    return TsType(ts, ctor, (Import(ts, package=package),) if package else ())


def reachable_types(shapes: Iterable[TypeShape]) -> list[type]:
    """Every model and enum reachable from the shapes, through the fields of models, sorted by full name."""
    seen: dict[type, None] = {}
    pending = list(shapes)
    while pending:
        shape = pending.pop()
        if shape.kind in ("list", "map"):
            if shape.element is not None:
                pending.append(shape.element)
            continue
        if shape.kind not in ("model", "enum") or shape.type in seen:
            continue
        seen[shape.type] = None
        if shape.kind == "model":
            pending.extend(f.shape for f in fields_of(shape.type))
    return sorted(seen, key=lambda t: f"{module_of(t)}.{t.__qualname__}")


def source_folder(target: Any) -> Path | None:
    """The folder of the Python source file that declares ``target``."""
    try:
        source = inspect.getsourcefile(target)
    except TypeError:
        source = None
    if source is None:
        module = sys.modules.get(getattr(target, "__module__", "") or "")
        source = getattr(module, "__file__", None)
    return Path(source).resolve().parent if source else None


@dataclass
class Layout:
    """Where generated files go: the namespace after ``segments_to_skip``, or beside the Python source.

    Args:
        segments_to_skip: Leading namespace segments left out of folders.
        beside_source: Put each file in the folder of the Python source declaring it, relative to ``root``. Falls
            back to the namespace for sources outside ``root``.
        root: The folder source folders are relative to; the output folder in beside-source mode.
    """

    segments_to_skip: int = 1
    beside_source: bool = False
    root: Path | None = None
    namespaces: dict[Any, list[str]] = field(default_factory=dict)

    def namespace_of(self, target: Any) -> list[str]:
        if target in self.namespaces:
            return self.namespaces[target]
        return namespace_segments(module_of(target), target.__name__)

    def folder(self, namespace: list[str], source: Any) -> str:
        """The folder, relative to the output, of an artifact in ``namespace`` declared by ``source``."""
        if self.beside_source and self.root is not None:
            declared = source_folder(source)
            if declared is not None:
                relative = os.path.relpath(declared, self.root.resolve())
                if not relative.startswith("..") and not os.path.isabs(relative):
                    return "" if relative == "." else Path(relative).as_posix()
        return "/".join(namespace[self.segments_to_skip :])

    def type_folder(self, target: type) -> str:
        return self.folder(self.namespace_of(target), target)


def relative_import(from_folder: str, to_folder: str, name: str) -> str:
    """The module specifier of ``name`` in ``to_folder`` as seen from a file in ``from_folder``."""
    source = [p for p in from_folder.split("/") if p]
    target = [p for p in to_folder.split("/") if p]
    common = 0
    while common < min(len(source), len(target)) and source[common] == target[common]:
        common += 1
    parts = [".."] * (len(source) - common) + target[common:] + [name]
    return "/".join(parts) if parts[0] == ".." else "./" + "/".join(parts)


def import_lines(mappings: Iterable[TsType], from_folder: str, layout: Layout, exclude: str = "") -> list[str]:
    """Sorted ``import { X } from '...';`` lines for the mappings, as seen from ``from_folder``."""
    resolved: set[tuple[str, str]] = set()
    for mapping in mappings:
        for item in mapping.imports:
            if item.name == exclude and item.target is not None:
                continue
            module = item.package or relative_import(from_folder, layout.type_folder(item.target), item.name)
            resolved.add((item.name, module))
    return [f"import {{ {name} }} from '{module}';" for name, module in sorted(resolved)]


def validate_path(path: str, source: str) -> None:
    """Refuse a path with a segment TypeScript tooling or the file system could misread."""
    for segment in path.removesuffix(".ts").split("/"):
        if not _SEGMENT.match(segment):
            raise ProxyGenerationError(f"'{source}' would generate the unsafe path segment '{segment}' ({path})")
