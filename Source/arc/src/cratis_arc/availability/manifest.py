# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The availability manifest file, format ``cratis-availability-manifest`` version 1.

The audiences, blocks, conditions, gates, context values, parts and suspendable parts of an application in the one
format every Arc implementation reads and writes. The schema and the shared test vectors live in
``Specifications/availability`` of Cratis/Arc.

* :func:`build_manifest` writes the manifest of an application; :func:`write_manifest` writes it to a folder.
* :func:`decode` reads one and checks its shape.
* :func:`decide` decides a part of a manifest over a context, which is what the shared vectors run.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..build import BuildOptions, register_build_step
from .engine import Environment, Part
from .engine import decide as decide_part

if TYPE_CHECKING:
    from ..application import Arc
    from .extension import AvailabilityExtension

__all__ = ["FILE_NAME", "FORMAT", "ManifestError", "build_manifest", "decide", "decode", "write_manifest"]

FORMAT = "cratis-availability-manifest"
FILE_NAME = "availability.json"
_LISTS = ("audiences", "blocks", "conditions", "contextValues", "scopes", "parts", "suspendable")


class ManifestError(ValueError):
    """A document that is not a version 1 availability manifest."""


def _extension(arc: Arc) -> AvailabilityExtension | None:
    return arc.features.get("availability")


def _named(expression: Any) -> list[dict[str, Any]]:
    if not isinstance(expression, dict):
        return []
    if expression.get("kind") == "named":
        return [expression]
    found = []
    for key in ("items", "condition"):
        value = expression.get(key)
        for item in value if isinstance(value, list) else [value]:
            found.extend(_named(item))
    return found


def build_manifest(arc: Arc) -> dict[str, Any]:
    """The manifest of ``arc`` as a JSON-ready dict. Without the availability extension, every list is empty."""
    extension = _extension(arc)
    if extension is None:
        return {"format": FORMAT, "version": 1, "origin": "Arc for Python", **{key: [] for key in _LISTS}}
    definition = extension.definition
    parts = extension.parts
    gates = [g for p in parts for g in p.gates] + [b["gate"] for b in definition.blocks]
    gates += [s["gate"] for s in definition.scopes]
    conditions = {c["name"]: c.get("description", "") for g in gates for c in _named(g)}
    return {
        "format": FORMAT,
        "version": 1,
        "origin": "Arc for Python",
        "audiences": [{"name": a["name"], "description": a["description"]} for a in definition.audiences],
        "blocks": [{"name": b["name"], "description": b["description"], "gate": b["gate"]} for b in definition.blocks],
        "conditions": [{"name": name, "description": conditions[name]} for name in sorted(conditions)],
        "contextValues": [
            {"name": v.name, "scope": "", "required": v.required, "origin": v.origin} for v in definition.values
        ],
        "scopes": sorted(
            ({"namespace": s["namespace"], "gate": s["gate"]} for s in definition.scopes),
            key=lambda s: s["namespace"],
        ),
        "parts": [
            {
                "name": p.name,
                "kind": p.kind,
                "module": p.module,
                "feature": p.feature,
                "slice": p.slice,
                "gates": list(p.gates),
            }
            for p in parts
        ],
        "suspendable": _suspendable(parts),
    }


def _suspendable(parts: list[Part]) -> list[dict[str, str]]:
    entries: dict[tuple[str, str], dict[str, str]] = {}
    for part in parts:
        location = [part.module, part.feature, part.slice]
        for depth, kind in enumerate(("module", "feature", "slice"), start=1):
            path = "/".join(s for s in location[:depth] if s)
            if path:
                entries[(path, kind)] = {"kind": kind, "path": path, "name": path.split("/")[-1]}
        entries[(part.path, "part")] = {"kind": "part", "path": part.path, "name": part.name}
    return [entries[key] for key in sorted(entries)]


def write_manifest(arc: Arc, directory: str | Path) -> Path:
    """Write the manifest of ``arc`` to ``directory/availability.json`` and return the path."""
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    path = target / FILE_NAME
    path.write_text(json.dumps(build_manifest(arc), indent=2) + "\n", encoding="utf-8")
    return path


def decode(document: str | bytes | dict[str, Any]) -> dict[str, Any]:
    """Read a manifest (JSON text or a parsed dict) and check its shape. Raises :class:`ManifestError`."""
    if isinstance(document, (str, bytes)):
        try:
            document = json.loads(document)
        except ValueError as error:
            raise ManifestError("The manifest is not JSON.") from error
    if not isinstance(document, dict) or document.get("format") != FORMAT or document.get("version") != 1:
        raise ManifestError("This is not a version 1 availability manifest.")
    if not isinstance(document.get("origin"), str):
        raise ManifestError("The manifest has no origin.")
    for key in _LISTS:
        if not isinstance(document.get(key), list):
            raise ManifestError(f"The manifest has no {key}.")
    return document


async def decide(document: dict[str, Any], name: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Decide the part ``name`` of a manifest over a context.

    ``context`` holds ``tenant``, ``user``, ``audiences``, ``suspended``, ``values`` and ``arguments`` (all optional).
    Returns ``{"available": bool, "reason": None | "NotAvailable" | "Suspended"}``. A part the manifest does not list
    is available. Raises ``AvailabilityFailure`` when it cannot be decided.
    """
    context = context or {}
    entry = next((p for p in document["parts"] if p["name"] == name), None)
    if entry is None:
        return {"available": True, "reason": None}
    part = Part(
        name=entry["name"],
        kind=entry["kind"],
        module=entry["module"],
        feature=entry["feature"],
        slice=entry["slice"],
        gates=tuple(entry["gates"]),
    )
    ambient: dict[str, Any] = dict(context.get("values") or {})
    ambient["tenant"] = context.get("tenant")
    ambient["identity"] = {"user": context.get("user"), "isSystem": False}
    if "arguments" in context:
        ambient["arguments"] = context["arguments"]
    held = list(context.get("audiences") or [])

    async def audiences() -> list[str]:
        return held

    environment = Environment(
        ambient=ambient,
        audiences=audiences,
        blocks={b["name"]: b["gate"] for b in document["blocks"]},
        suspended=list(context.get("suspended") or []),
    )
    decision = await decide_part(part, environment)
    return {"available": decision.is_available, "reason": decision.reason}


def _build_step(arc: Arc, options: BuildOptions) -> str | None:
    """``cratis-arc build`` step: write the manifest to ``[tool.cratis-arc] availability`` (relative to the project)
    or ``ArcOptions.metadata_directory``. Nothing to do without the availability extension or a folder."""
    if _extension(arc) is None:
        return None
    configured = options.settings.get("availability") or arc.options.metadata_directory
    if not configured:
        return None
    directory = Path(configured)
    path = write_manifest(arc, directory if directory.is_absolute() else options.root / directory)
    return f"Availability manifest in {path}"


register_build_step("availability", _build_step)
