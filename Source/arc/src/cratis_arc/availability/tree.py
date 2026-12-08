# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The availability tree: the structure of an application as clients navigate it for what is available.

Modules, features, sub-features and slices are nested objects; each command and query is the full name the server
reports it by when it is not available. A client derives what is available at every level from the parts the server
lists, so it needs this structure to know which parts sit below which level.

Set ``availability_tree`` in ``[tool.cratis-arc]`` to the file to write::

    [tool.cratis-arc]
    availability_tree = "frontend/src/generated/availability.ts"

``isAvailable`` and ``reason`` are members of every node on the client, so a level or part cannot be named like that.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..build import BuildOptions, register_build_step

if TYPE_CHECKING:
    from ..application import Arc

__all__ = ["AvailabilityTreeError", "build_tree", "write_tree"]

_RESERVED = ("isAvailable", "reason")
_IDENTIFIER = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
_DOC = (
    "/**\n"
    " * The structure of the application for availability: modules, features, sub-features and slices, with the\n"
    " * commands and queries as the full names the server knows them by.\n"
    " * Pass it to `useAvailability` to navigate what is available.\n"
    " */\n"
)


class AvailabilityTreeError(ValueError):
    """A name that cannot be part of the tree."""


def _segments(module: str, feature: str, slice_: str, name: str) -> list[str]:
    return [s for s in [module, *feature.split("."), slice_] if s] + [name.rsplit(".", 1)[-1]]


def _add(root: dict[str, Any], segments: list[str], name: str) -> None:
    level = root
    for index, segment in enumerate(segments):
        where = ".".join(segments[: index + 1])
        if segment in _RESERVED:
            raise AvailabilityTreeError(
                f"'{where}' (for {name}) cannot be part of the availability tree: "
                f"'{segment}' is a member of every node. Rename it."
            )
        if index == len(segments) - 1:
            if segment in level:
                raise AvailabilityTreeError(
                    f"'{where}' is both a part ({name}) and the name of a module, feature or slice. Rename one."
                )
            level[segment] = name
            return
        child = level.setdefault(segment, {})
        if not isinstance(child, dict):
            raise AvailabilityTreeError(
                f"'{where}' is both a part ({child}) and the name of a module, feature or slice. Rename one."
            )
        level = child


def _key(name: str) -> str:
    return name if _IDENTIFIER.match(name) else "'" + name.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _write(level: dict[str, Any], depth: int) -> str:
    if not level:
        return "{}"
    indent = " " * ((depth + 1) * 4)
    lines = []
    for name in sorted(level):
        value = level[name]
        rendered = (
            _write(value, depth + 1)
            if isinstance(value, dict)
            else "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
        )
        lines.append(f"{indent}{_key(name)}: {rendered}")
    return "{\n" + ",\n".join(lines) + "\n" + " " * (depth * 4) + "}"


def build_tree(arc: Arc) -> str:
    """The TypeScript module of the tree of ``arc``. Without the availability extension it holds no parts."""
    extension = arc.features.get("availability")
    root: dict[str, Any] = {}
    for part in extension.parts if extension is not None else []:
        _add(root, _segments(part.module, part.feature, part.slice, part.name), part.name)
    return f"{_DOC}export const availability = {_write(root, 0)} as const;\n"


def write_tree(arc: Arc, path: str | Path) -> Path:
    """Write the tree of ``arc`` to ``path``, leaving an unchanged file alone, and return the path."""
    from ..proxies.generator import marked

    target = Path(path)
    content = marked("availability", build_tree(arc))
    if not target.is_file() or target.read_text(encoding="utf-8") != content:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return target


def _tree_step(arc: Arc, options: BuildOptions) -> str | None:
    configured = options.settings.get("availability_tree")
    if not configured:
        return None
    target = write_tree(arc, options.root / str(configured))
    return f"Availability tree in {target}"


register_build_step("availability-tree", _tree_step)
