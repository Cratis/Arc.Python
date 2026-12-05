# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""What a developer switched on or off while the application runs (Lens drives it).

* ``enabledAudiences``: audiences every caller holds
* ``disabledAudiences``: audiences no caller holds; wins over the enabled ones
* ``enabledPaths``: paths (``"Fleet/Billing"``) available whatever their gates say
* ``disabledPaths``: paths that are not available; wins over the enabled ones

A path covers everything beneath it, by whole segments. The overrides apply to the whole application.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from ..structure import location_segments, within
from .engine import Part

__all__ = ["AvailabilityOverrides"]

_KEYS = ("enabledAudiences", "disabledAudiences", "enabledPaths", "disabledPaths")


def _clean(values: Any) -> tuple[str, ...]:
    if not isinstance(values, list):
        return ()
    cleaned = {v.strip() for v in values if isinstance(v, str) and v.strip()}
    return tuple(sorted(cleaned))


@dataclass(frozen=True)
class AvailabilityOverrides:
    enabled_audiences: tuple[str, ...] = field(default=())
    disabled_audiences: tuple[str, ...] = field(default=())
    enabled_paths: tuple[str, ...] = field(default=())
    disabled_paths: tuple[str, ...] = field(default=())

    @classmethod
    def from_wire(cls, body: Any) -> AvailabilityOverrides:
        """Overrides from a request body: unknown keys dropped, blanks and duplicates removed, every list sorted."""
        source = body if isinstance(body, dict) else {}
        return cls(*(_clean(source.get(key)) for key in _KEYS))

    def to_wire(self) -> dict[str, list[str]]:
        values = (self.enabled_audiences, self.disabled_audiences, self.enabled_paths, self.disabled_paths)
        return {key: list(value) for key, value in zip(_KEYS, values, strict=True)}

    @property
    def is_empty(self) -> bool:
        return not (self.enabled_audiences or self.disabled_audiences or self.enabled_paths or self.disabled_paths)

    def switch(self, part: Part) -> Literal["on", "off", "none"]:
        """What the overrides say about a part. Off wins over on."""
        segments = location_segments(part.module, part.feature, part.slice)
        if any(within(segments, path) for path in self.disabled_paths):
            return "off"
        if any(within(segments, path) for path in self.enabled_paths):
            return "on"
        return "none"

    def audiences(self, held: Iterable[str]) -> list[str]:
        """The audiences a caller holds once the overrides are applied to what it really holds."""
        names = dict.fromkeys([*held, *self.enabled_audiences])
        return [name for name in names if name not in self.disabled_audiences]
