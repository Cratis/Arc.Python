# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""What a caller switches on or off for its own requests, and how it is encoded.

Overrides travel with every request in ``x-cratis-availability-overrides`` and are never kept: they change only what
that request sees. They are encoded against the entries of the application, which ``/.cratis/availability/model``
reports with their version (v1):

* the entries are the declared audiences sorted ordinal and prefixed ``audience:``, followed by every module, feature
  and slice path sorted ordinal and prefixed ``part:``;
* the manifest version is the first 16 lowercase hexadecimal characters of the SHA-256 of the entries joined with a
  line feed, in UTF-8;
* every entry gets two bits in entry order, packed least significant bit first into bytes: ``00`` none, ``01`` on,
  ``10`` off, ``11`` reserved;
* the value is ``v1.<manifestVersion>.<base64url without padding>``; trailing zero bytes may be left out.

A path covers everything beneath it, by whole segments, and off wins over on.
"""

from __future__ import annotations

import base64
import binascii
import enum
import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from ..rehearsals.model import OverridePermission
from ..structure import location_segments, within
from .engine import Part

__all__ = [
    "AUDIENCE_PREFIX",
    "ENCODING_VERSION",
    "MAXIMUM_LENGTH",
    "PART_PREFIX",
    "AvailabilityOverrides",
    "AvailabilitySwitch",
    "OverrideDecodeError",
    "OverrideDecodeFailure",
    "OverrideManifest",
    "decode_overrides",
    "encode_overrides",
]

ENCODING_VERSION = "v1"
MAXIMUM_LENGTH = 16384
AUDIENCE_PREFIX = "audience:"
PART_PREFIX = "part:"

_KEYS = ("enabledAudiences", "disabledAudiences", "enabledPaths", "disabledPaths")
_HEX = re.compile(r"^[0-9a-f]{16}$")
_BASE64URL = re.compile(r"^[A-Za-z0-9_-]*$")


def _clean(values: Any) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    cleaned = {v.strip() for v in values if isinstance(v, str) and v.strip()}
    return tuple(sorted(cleaned))


@dataclass(frozen=True)
class AvailabilityOverrides:
    """Audiences and paths (``"Fleet/Billing"``) a caller switched on or off. Off wins over on."""

    enabled_audiences: tuple[str, ...] = field(default=())
    disabled_audiences: tuple[str, ...] = field(default=())
    enabled_paths: tuple[str, ...] = field(default=())
    disabled_paths: tuple[str, ...] = field(default=())

    @classmethod
    def from_wire(cls, body: Any) -> AvailabilityOverrides:
        """Overrides from their JSON form: unknown keys dropped, blanks and duplicates removed, every list sorted."""
        source = body if isinstance(body, dict) else {}
        return cls(*(_clean(source.get(key)) for key in _KEYS))

    def to_wire(self) -> dict[str, list[str]]:
        values = (self.enabled_audiences, self.disabled_audiences, self.enabled_paths, self.disabled_paths)
        return {key: list(value) for key, value in zip(_KEYS, values, strict=True)}

    @property
    def is_empty(self) -> bool:
        return not (self.enabled_audiences or self.disabled_audiences or self.enabled_paths or self.disabled_paths)

    def permitted_by(self, permission: OverridePermission) -> AvailabilityOverrides:
        """What ``permission`` lets apply: everything when widening, only what switches off when narrowing, nothing
        otherwise."""
        if permission is OverridePermission.WIDEN:
            return self
        if permission is OverridePermission.NARROW:
            return replace(self, enabled_audiences=(), enabled_paths=())
        return AvailabilityOverrides()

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


class AvailabilitySwitch(enum.IntEnum):
    """The two bits of an entry."""

    NONE = 0
    ON = 1
    OFF = 2


@dataclass(frozen=True)
class OverrideManifest:
    """The ordered entries overrides are encoded against, and their version."""

    entries: tuple[str, ...]
    version: str

    @classmethod
    def of(cls, audiences: Iterable[str], part_paths: Iterable[str]) -> OverrideManifest:
        """The manifest of the declared audiences and the module, feature and slice paths of the application."""
        entries = (
            *(AUDIENCE_PREFIX + a for a in sorted(set(audiences), key=_ordinal)),
            *(PART_PREFIX + p for p in sorted(set(part_paths), key=_ordinal)),
        )
        version = hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()[:16]
        return cls(entries, version)


def _ordinal(value: str) -> bytes:
    # Ordinal order compares UTF-16 code units, as Arc on .NET does; for the names used here that is the code point
    # order of their UTF-16 encoding.
    return value.encode("utf-16-be")


class OverrideDecodeFailure(enum.Enum):
    """Why overrides could not be decoded. They are dropped and logged; the request runs without them."""

    MALFORMED = "Malformed"
    UNSUPPORTED_ENCODING = "UnsupportedEncoding"
    MANIFEST_VERSION_MISMATCH = "ManifestVersionMismatch"
    UNASSIGNED_SWITCH_VALUE = "UnassignedSwitchValue"


class OverrideDecodeError(ValueError):
    """Overrides could not be decoded."""

    def __init__(self, failure: OverrideDecodeFailure) -> None:
        self.failure = failure
        super().__init__(failure.value)


def _byte_count(entries: int) -> int:
    return (entries * 2 + 7) // 8


def encode_overrides(
    manifest: OverrideManifest, switches: Mapping[str, AvailabilitySwitch | Literal["on", "off", "none"]]
) -> str:
    """The ``v1`` text of ``switches`` (entry to switch) against ``manifest``.

    >>> manifest = OverrideManifest.of(["Plus", "Preview"], ["Fleet", "Fleet/Billing"])
    >>> encode_overrides(manifest, {"audience:Plus": "on", "part:Fleet/Billing": "off"})
    'v1.69cd5d8b63aa83f5.gQ'
    """
    values = {"none": AvailabilitySwitch.NONE, "on": AvailabilitySwitch.ON, "off": AvailabilitySwitch.OFF}
    data = bytearray(_byte_count(len(manifest.entries)))
    for index, entry in enumerate(manifest.entries):
        raw = switches.get(entry, AvailabilitySwitch.NONE)
        value = values[raw] if isinstance(raw, str) else AvailabilitySwitch(raw)
        data[index // 4] |= int(value) << ((index % 4) * 2)
    while data and data[-1] == 0:
        data.pop()
    text = base64.urlsafe_b64encode(bytes(data)).decode("ascii").rstrip("=")
    return f"{ENCODING_VERSION}.{manifest.version}.{text}"


def _decode_base64url(value: str) -> bytes | None:
    if len(value) % 4 == 1 or not _BASE64URL.fullmatch(value):
        return None
    try:
        data = base64.urlsafe_b64decode(value + "=" * ((4 - len(value) % 4) % 4))
    except (binascii.Error, ValueError):
        return None
    # Only the canonical spelling is accepted: the unused bits of the last character must be zero.
    if base64.urlsafe_b64encode(data).decode("ascii").rstrip("=") != value:
        return None
    return data


def _bits_beyond(data: bytes, entries: int) -> bool:
    used = entries * 2
    if len(data) * 8 <= used:
        return False
    in_last = used - (len(data) - 1) * 8
    return data[-1] != 0 if in_last <= 0 else (data[-1] >> in_last) != 0


def decode_overrides(text: str | None, manifest: OverrideManifest) -> AvailabilityOverrides:
    """The overrides of a ``v1`` text encoded against ``manifest``.

    Raises:
        OverrideDecodeError: The text is malformed, of another encoding or manifest version, or uses ``11``.
    """
    if text is None or len(text) > MAXIMUM_LENGTH:
        raise OverrideDecodeError(OverrideDecodeFailure.MALFORMED)
    parts = text.split(".")
    if len(parts) != 3:
        raise OverrideDecodeError(OverrideDecodeFailure.MALFORMED)
    version, manifest_version, bits = parts
    if version != ENCODING_VERSION:
        raise OverrideDecodeError(OverrideDecodeFailure.UNSUPPORTED_ENCODING)
    if not _HEX.fullmatch(manifest_version):
        raise OverrideDecodeError(OverrideDecodeFailure.MALFORMED)
    if manifest_version != manifest.version:
        raise OverrideDecodeError(OverrideDecodeFailure.MANIFEST_VERSION_MISMATCH)
    data = _decode_base64url(bits)
    count = len(manifest.entries)
    if data is None or len(data) > _byte_count(count) or _bits_beyond(data, count):
        raise OverrideDecodeError(OverrideDecodeFailure.MALFORMED)

    enabled_audiences: list[str] = []
    disabled_audiences: list[str] = []
    enabled_paths: list[str] = []
    disabled_paths: list[str] = []
    for index, entry in enumerate(manifest.entries):
        if index // 4 >= len(data):
            break
        value = (data[index // 4] >> ((index % 4) * 2)) & 3
        if value == 3:
            raise OverrideDecodeError(OverrideDecodeFailure.UNASSIGNED_SWITCH_VALUE)
        if value == 0:
            continue
        on = value == AvailabilitySwitch.ON
        if entry.startswith(AUDIENCE_PREFIX):
            (enabled_audiences if on else disabled_audiences).append(entry[len(AUDIENCE_PREFIX) :])
        elif entry.startswith(PART_PREFIX):
            (enabled_paths if on else disabled_paths).append(entry[len(PART_PREFIX) :])
    return AvailabilityOverrides(
        _clean(enabled_audiences), _clean(disabled_audiences), _clean(enabled_paths), _clean(disabled_paths)
    )
