# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""``cratis-arc build``: the build-time outputs of an application, produced by pluggable steps.

The built-in ``proxies`` step generates TypeScript proxies when an output folder is configured. Integrations add
their own writers (event model, availability metadata...)::

    from cratis_arc.build import BuildOptions, register_build_step

    def write_event_model(arc: Arc, options: BuildOptions) -> str | None:
        ...
        return "Wrote the event model"

    register_build_step("event-model", write_event_model)

A step is registered when its module is imported: by the application itself, from the modules listed in
:data:`BUILTIN_STEP_MODULES`, or through the ``cratis_arc.build_steps`` entry point group (the entry point loads the
module, or names the step function directly).

Configuration comes from ``[tool.cratis-arc]`` in the nearest ``pyproject.toml``::

    [tool.cratis-arc]
    app = "library.app:arc"
    proxies = "frontend/src/api"   # output folder, relative to pyproject.toml
    segments_to_skip = 1
    beside_source = false
    availability_tree = "frontend/src/generated/availability.ts"   # optional: the structure clients navigate
"""

from __future__ import annotations

import importlib
import logging
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .application import Arc

__all__ = [
    "BUILTIN_STEP_MODULES",
    "BuildOptions",
    "BuildStep",
    "BuildStepResult",
    "find_configuration",
    "register_build_step",
    "registered_build_steps",
    "run_build",
]

logger = logging.getLogger("cratis_arc.build")

ENTRY_POINT_GROUP = "cratis_arc.build_steps"

# Modules of this package that register build steps when imported. Missing ones are skipped.
BUILTIN_STEP_MODULES: tuple[str, ...] = (
    "cratis_arc.event_model",
    "cratis_arc.availability.manifest",
    "cratis_arc.availability.tree",
)


@dataclass
class BuildOptions:
    """What ``cratis-arc build`` was asked to produce.

    Args:
        root: The project folder: the folder of ``pyproject.toml``, or the working directory.
        proxies: The proxy output folder; ``None`` skips proxy generation.
        segments_to_skip: Leading namespace segments left out of proxy folders; ``None`` uses the application's.
        beside_source: Place proxies beside the Python source that declares them.
        remove_stale: Remove generated proxies of artifacts that no longer exist.
        settings: The whole ``[tool.cratis-arc]`` table, for steps with their own keys.
    """

    root: Path = field(default_factory=Path.cwd)
    proxies: Path | None = None
    segments_to_skip: int | None = None
    beside_source: bool = False
    remove_stale: bool = True
    settings: dict[str, Any] = field(default_factory=dict)


BuildStep = Callable[["Arc", BuildOptions], Any]


@dataclass(frozen=True)
class BuildStepResult:
    """The outcome of one step: its name and what it reported (``None`` when it had nothing to do)."""

    name: str
    message: str | None


_STEPS: dict[str, BuildStep] = {}


def register_build_step(name: str, step: BuildStep) -> BuildStep:
    """Register (or replace) a build step. Steps run in registration order; returns ``step``."""
    _STEPS[name] = step
    return step


def registered_build_steps() -> dict[str, BuildStep]:
    """The registered steps, after loading the built-in step modules and the entry points."""
    _load_step_modules()
    return dict(_STEPS)


def _load_step_modules() -> None:
    for module in BUILTIN_STEP_MODULES:
        try:
            importlib.import_module(module)
        except ModuleNotFoundError as error:
            if error.name != module:
                raise
    for entry in entry_points(group=ENTRY_POINT_GROUP):
        loaded = entry.load()
        if callable(loaded) and entry.name not in _STEPS:
            register_build_step(entry.name, loaded)


def _proxies_step(arc: Arc, options: BuildOptions) -> str | None:
    if options.proxies is None:
        return None
    from .proxies import generate_proxies

    result = generate_proxies(
        arc,
        options.proxies,
        segments_to_skip=options.segments_to_skip,
        beside_source=options.beside_source,
        remove_stale=options.remove_stale,
    )
    return (
        f"Proxies in {options.proxies}: {len(result.written)} written, {len(result.unchanged)} unchanged, "
        f"{len(result.removed)} removed"
    )


register_build_step("proxies", _proxies_step)


def run_build(arc: Arc, options: BuildOptions, only: list[str] | None = None) -> list[BuildStepResult]:
    """Build the application and run every registered step (or the ones named in ``only``)."""
    arc.build()
    steps = registered_build_steps()
    unknown = [n for n in only or [] if n not in steps]
    if unknown:
        raise KeyError(f"Unknown build step(s): {', '.join(unknown)}. Known: {', '.join(steps)}")
    results = []
    for name, step in steps.items():
        if only and name not in only:
            continue
        outcome = step(arc, options)
        message = None if outcome is None else str(outcome)
        logger.info("%s: %s", name, message or "nothing to do")
        results.append(BuildStepResult(name, message))
    return results


def find_configuration(start: Path | None = None) -> tuple[Path, dict[str, Any]] | None:
    """The folder of the nearest ``pyproject.toml`` with a ``[tool.cratis-arc]`` table, and that table."""
    folder = (start or Path.cwd()).resolve()
    for candidate in [folder, *folder.parents]:
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file():
            with pyproject.open("rb") as stream:
                table = tomllib.load(stream).get("tool", {}).get("cratis-arc")
            if isinstance(table, dict):
                return candidate, table
    return None
