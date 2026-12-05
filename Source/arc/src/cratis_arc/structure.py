# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The structure of an application: what ``GET /.cratis/structure`` answers, the same shape as Arc on .NET.

Modules hold features, features hold sub-features and slices, and every slice lists its commands and read models::

    {"modules": [{"name": "Fleet", "path": "Fleet", "features": [{"name": "Vessels", "path": "Fleet/Vessels",
      "features": [], "slices": [{"name": "Dock", "path": "Fleet/Vessels/Dock",
      "parts": [{"name": "DockVessel", "fullName": "Library.Fleet.Vessels.Dock.DockVessel", "kind": "Command"}]}]}],
      "slices": []}]}

A *path* is the names from the module down, joined with ``/``. ``Fleet.Quality.Scores.Rank`` (after the skipped
segments) is the slice ``Rank`` of the sub-feature ``Scores`` of the feature ``Quality`` of the module ``Fleet``:
``Fleet/Quality/Scores/Rank``. Parts that belong to no module are in a module with an empty name; a part with no
slice is in a slice named after it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from .descriptors import SliceLocation
from .naming import DisplayStyle, display, kebab

if TYPE_CHECKING:
    from .application import Arc

__all__ = ["COMMAND_KIND", "READ_MODEL_KIND", "SEPARATOR", "application_structure", "location_segments", "within"]

SEPARATOR = "/"
COMMAND_KIND = "Command"
READ_MODEL_KIND = "ReadModel"


def location_segments(module: str, feature: str, slice: str) -> list[str]:
    """The path segments of a location: the module, each (dotted) feature, then the slice, without empty ones."""
    return [s for s in [module, *feature.split("."), slice] if s]


def within(segments: Sequence[str], ancestor: str) -> bool:
    """Whether ``segments`` are, or sit beneath, the path ``ancestor``. Whole segments only.

    >>> within(["Fleet", "Quality"], "Fleet")
    True
    >>> within(["Fleets"], "Fleet")
    False
    """
    prefix = [s for s in ancestor.split(SEPARATOR) if s]
    return bool(prefix) and len(prefix) <= len(segments) and list(segments[: len(prefix)]) == prefix


def _display_name(name: str, identifier: str | None, style: DisplayStyle) -> str:
    if identifier:
        return display(identifier, style)
    if style in ("pascal_case", "as_declared"):
        return name
    return display(kebab(name), style)


def _is_built_in(target: Any) -> bool:
    return bool(getattr(target, "__arc_built_in__", False))


def application_structure(arc: Arc) -> dict[str, Any]:
    """The structure of the commands and read models of ``arc``, as ``/.cratis/structure`` answers it."""
    arc.build()
    skip = arc.options.segments_to_skip
    style = arc.options.display_names
    entries: list[tuple[SliceLocation, dict[str, str]]] = []
    for command in arc.commands:
        part = {
            "name": _display_name(command.name, command.id, style),
            "fullName": command.full_name,
            "kind": COMMAND_KIND,
        }
        entries.append((command.location(skip), part))
    for read_model in arc.read_models:
        if _is_built_in(read_model.type):
            continue
        part = {
            "name": _display_name(read_model.name, read_model.id, style),
            "fullName": read_model.full_name,
            "kind": READ_MODEL_KIND,
        }
        entries.append((read_model.location(skip), part))
    for query in arc.queries:
        if query.read_model is None:
            part = {"name": query.name, "fullName": query.fully_qualified_name, "kind": READ_MODEL_KIND}
            entries.append((query.location(skip), part))

    modules: dict[str, list[tuple[list[str], dict[str, str]]]] = {}
    for location, part in entries:
        modules.setdefault(location.module, []).append((location_segments("", location.feature, location.slice), part))

    result = []
    for name in sorted(modules):
        features, slices = _node(name, modules[name])
        result.append({"name": name, "path": name, "features": features, "slices": slices})
    return {"modules": result}


def _join(path: str, name: str) -> str:
    return name if not path else f"{path}{SEPARATOR}{name}"


def _node(path: str, entries: list[tuple[list[str], dict[str, str]]]) -> tuple[list[Any], list[Any]]:
    # Each entry is (remaining segments, part): the last remaining segment is the slice, those before it features.
    slices: dict[str, list[dict[str, str]]] = {}
    deeper: dict[str, list[tuple[list[str], dict[str, str]]]] = {}
    for segments, part in entries:
        if len(segments) <= 1:
            slice_name = segments[0] if segments else part["name"]
            group = slices.setdefault(slice_name, [])
            if part not in group:
                group.append(part)
        else:
            deeper.setdefault(segments[0], []).append((segments[1:], part))

    slice_list: list[dict[str, Any]] = []
    for name in sorted(slices):
        parts = sorted(slices[name], key=lambda p: p["name"])
        slice_list.append({"name": name, "path": _join(path, name), "parts": parts})
    feature_list = []
    for name in sorted(deeper):
        child_path = _join(path, name)
        features, child_slices = _node(child_path, deeper[name])
        feature_list.append({"name": name, "path": child_path, "features": features, "slices": child_slices})
    return feature_list, slice_list
