# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Read-model overlays: what a read sees in a rehearsal or a branch.

Chronicle keeps the read models of a rehearsal and of a branch next to production's, with a suffix: the ``accounts``
collection of the rehearsal ``Staging`` is ``accounts~staging``, of a branch of production ``accounts~{branch}`` and of
a branch of ``Staging`` ``accounts~staging~{branch}``. Each holds only the instances it changed, created or removed.

A :class:`ReadModelOverlay` lists those layers, nearest first, on top of production's read models:

* a rehearsal is one layer and sees production live;
* a branch of production is one layer and sees production as it was when the branch started, its *fork point*: only
  the instances production last changed at or before it;
* a branch of a rehearsal is two layers, the branch and then the rehearsal, and sees the rehearsal live.

A read runs through the overlay of the current work: one entered with :func:`enter_read_model_overlay`, otherwise the
rehearsal the work runs in, otherwise production.
"""

from __future__ import annotations

import contextvars
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .model import physical_name
from .resolution import rehearsal_of

if TYPE_CHECKING:
    from ..context import ArcContext

__all__ = [
    "BRANCH_SUFFIX_LENGTH",
    "OVERLAY_SEPARATOR",
    "PRODUCTION_OVERLAY",
    "EmptyReadModelOverlayLayer",
    "ReadModelOverlay",
    "ReadModelOverlayLayer",
    "branch_suffix_for",
    "current_read_model_overlay",
    "enter_read_model_overlay",
    "enter_read_model_overlay_in",
    "entered_read_model_overlay",
]

OVERLAY_SEPARATOR = "~"
"""Separates a name from the suffix of a rehearsal or branch."""
BRANCH_SUFFIX_LENGTH = 10
"""The number of characters of a branch suffix."""
_BASE32 = "abcdefghijklmnopqrstuvwxyz234567"


def branch_suffix_for(branch_id: str) -> str:
    """The suffix Chronicle gives the collections of a branch: the first ten characters of the lowercase base32 form of
    the SHA-256 of its id."""
    result: list[str] = []
    buffer = bits = 0
    for value in hashlib.sha256(branch_id.encode("utf-8")).digest():
        buffer = ((buffer << 8) | value) & 0xFFFF
        bits += 8
        while bits >= 5 and len(result) < BRANCH_SUFFIX_LENGTH:
            result.append(_BASE32[(buffer >> (bits - 5)) & 31])
            bits -= 5
        if len(result) == BRANCH_SUFFIX_LENGTH:
            break
    return "".join(result)


class EmptyReadModelOverlayLayer(ValueError):
    """A layer names neither a rehearsal nor a branch."""

    def __init__(self) -> None:
        super().__init__("A read-model overlay layer needs a rehearsal, a branch or both")


@dataclass(frozen=True)
class ReadModelOverlayLayer:
    """One layer of an overlay: a rehearsal (its lowercased name), a branch (its suffix), or a branch of a rehearsal.

    Raises:
        EmptyReadModelOverlayLayer: Neither is given.
    """

    rehearsal: str | None = None
    branch: str | None = None

    def __post_init__(self) -> None:
        if not self.rehearsal and not self.branch:
            raise EmptyReadModelOverlayLayer()
        object.__setattr__(self, "rehearsal", self.rehearsal or None)
        object.__setattr__(self, "branch", self.branch or None)

    @property
    def suffix(self) -> str:
        """What the layer's read models are suffixed with: ``staging``, ``{branch}`` or ``staging~{branch}``."""
        if self.rehearsal is None:
            return self.branch or ""
        if self.branch is None:
            return self.rehearsal
        return f"{self.rehearsal}{OVERLAY_SEPARATOR}{self.branch}"

    @classmethod
    def for_rehearsal(cls, rehearsal: str) -> ReadModelOverlayLayer:
        """The layer of the rehearsal ``rehearsal``."""
        return cls(physical_name(rehearsal), None)

    @classmethod
    def for_branch(cls, branch: str, rehearsal: str | None = None) -> ReadModelOverlayLayer:
        """The layer of the branch with the suffix ``branch``, of ``rehearsal`` or of production."""
        return cls(physical_name(rehearsal) if rehearsal else None, branch)

    def event_store_namespace(self, namespace: str) -> str:
        """The namespace of the event store the layer's events, and the record of what it removed, are kept in: the
        rehearsal's, ``{namespace}~{rehearsal}``, or production's for a branch of production."""
        return namespace if self.rehearsal is None else f"{namespace}{OVERLAY_SEPARATOR}{self.rehearsal}"

    def event_store_name(self, name: str) -> str:
        """The name of a collection of the event store for the layer: suffixed with the branch for a branch."""
        return name if self.branch is None else f"{name}{OVERLAY_SEPARATOR}{self.branch}"

    def __str__(self) -> str:
        return self.suffix


@dataclass(frozen=True)
class ReadModelOverlay:
    """The layers a read sees on top of production's read models, nearest first, and for a branch of production the
    fork point: the sequence number up to which production's read models are seen."""

    layers: tuple[ReadModelOverlayLayer, ...] = ()
    fork_point: int | None = None

    @property
    def is_production(self) -> bool:
        """Whether the read sees production only."""
        return not self.layers

    @property
    def suffixes(self) -> tuple[str, ...]:
        return tuple(layer.suffix for layer in self.layers)

    @classmethod
    def for_rehearsal(cls, rehearsal: str) -> ReadModelOverlay:
        """The overlay of the rehearsal ``rehearsal``: its read models over production's, live."""
        return cls((ReadModelOverlayLayer.for_rehearsal(rehearsal),))

    @classmethod
    def for_branch(
        cls, branch_id: str, rehearsal: str | None = None, fork_point: int | None = None
    ) -> ReadModelOverlay:
        """The overlay of the branch with the id ``branch_id``.

        A branch of production sees production at ``fork_point``; a branch of ``rehearsal`` sees the rehearsal live.
        """
        branch = branch_suffix_for(branch_id)
        if rehearsal is None:
            return cls((ReadModelOverlayLayer.for_branch(branch),), fork_point)
        layers = (ReadModelOverlayLayer.for_branch(branch, rehearsal), ReadModelOverlayLayer.for_rehearsal(rehearsal))
        return cls(layers)

    def apply(self, name: str, layer: int) -> str:
        """The name of ``name`` (a collection or table) in the layer ``layer``."""
        return f"{name}{OVERLAY_SEPARATOR}{self.layers[layer].suffix}"


PRODUCTION_OVERLAY = ReadModelOverlay()

_entered: contextvars.ContextVar[ReadModelOverlay | None] = contextvars.ContextVar(
    "cratis_arc_read_model_overlay", default=None
)


def entered_read_model_overlay() -> ReadModelOverlay | None:
    """The overlay entered with :func:`enter_read_model_overlay` on this task, if any."""
    return _entered.get()


@contextmanager
def enter_read_model_overlay(overlay: ReadModelOverlay) -> Iterator[ReadModelOverlay]:
    """Read through ``overlay`` in the block, whatever the work runs in: for example the read models of a branch."""
    token = _entered.set(overlay)
    try:
        yield overlay
    finally:
        _entered.reset(token)


def enter_read_model_overlay_in(context: contextvars.Context, overlay: ReadModelOverlay) -> None:
    """Enter ``overlay`` for everything that runs in ``context``, a detached context such as
    :func:`~cratis_arc.rehearsals.detached_context` gives, for work that outlives the block it is started in."""
    context.run(_entered.set, overlay)


def current_read_model_overlay(context: ArcContext | None = None) -> ReadModelOverlay:
    """The overlay reads go through: the entered one, otherwise the rehearsal ``context`` (or the current work) runs
    in, otherwise production."""
    entered = _entered.get()
    if entered is not None:
        return entered
    if context is None:
        from ..context import current_context

        context = current_context()
    rehearsal = rehearsal_of(context).rehearsal
    return PRODUCTION_OVERLAY if rehearsal is None else ReadModelOverlay.for_rehearsal(rehearsal.name)
