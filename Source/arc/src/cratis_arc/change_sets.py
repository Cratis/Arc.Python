# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Change sets: what changed between two snapshots of an observable collection query.

The multiplexed hubs honor the ``transferMode`` a subscriber asks for:

* ``full`` sends every snapshot as it is, without a change set.
* ``delta`` sends the first snapshot, then only a ``changeSet`` (``added``, ``replaced``, ``removed``) without
  ``data``. When the query is sorted or paged and appending the added items would not reproduce the order of the new
  snapshot, the snapshot is sent instead.
* Anything else (or nothing) sends the snapshot and a change set every time.

Items are compared on their wire (camelCase JSON) form and matched by identity: the ``id`` key, matched
case-insensitively, or the key an observable names with ``identity_key``. A collection whose items carry no
identity is always sent as a snapshot, as Arc on .NET does.
"""

from __future__ import annotations

import enum
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .naming import camel

__all__ = ["ChangeSet", "ChangeSetShaper", "TransferMode", "compute_change_set", "identity_key_of", "reproduces_order"]

DEFAULT_IDENTITY_KEY = "id"


class TransferMode(enum.Enum):
    """How much of each snapshot a subscription receives."""

    FULL = "full"
    DELTA = "delta"
    DEFAULT = "default"

    @classmethod
    def parse(cls, value: Any) -> TransferMode:
        """``full`` and ``delta`` match case-insensitively; any other value is served as no preference."""
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered == "full":
                return cls.FULL
            if lowered == "delta":
                return cls.DELTA
        return cls.DEFAULT


@dataclass
class ChangeSet:
    """The items added, replaced (same identity, new content) and removed since the previous snapshot."""

    added: list[Any] = field(default_factory=list)
    replaced: list[Any] = field(default_factory=list)
    removed: list[Any] = field(default_factory=list)

    def to_wire(self) -> dict[str, list[Any]]:
        return {"added": list(self.added), "replaced": list(self.replaced), "removed": list(self.removed)}


def identity_key_of(items: Sequence[Any], key: str | None = None) -> str | None:
    """The key that carries the identity of the items, found on the first one, or ``None`` when there is none.

    ``key`` names it explicitly (snake_case or camelCase); otherwise ``id`` is looked up case-insensitively.
    """
    first = next((item for item in items if isinstance(item, dict)), None)
    if first is None:
        return None
    wanted = {(key or DEFAULT_IDENTITY_KEY).lower(), camel(key or DEFAULT_IDENTITY_KEY).lower()}
    return next((k for k in first if isinstance(k, str) and k.lower() in wanted), None)


def _identity(item: Any, key: str) -> Any:
    value = item.get(key) if isinstance(item, dict) else None
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    return value


def _canonical(item: Any) -> str:
    return json.dumps(item, sort_keys=True, separators=(",", ":"), default=str)


def compute_change_set(previous: Sequence[Any] | None, current: Sequence[Any], key: str) -> ChangeSet:
    """The change set between two wire snapshots whose items carry their identity under ``key``.

    The first snapshot (``previous`` is ``None``) reports every item as added. Items without an identity are left out.
    """
    if previous is None:
        return ChangeSet(added=list(current))
    before: dict[Any, Any] = {}
    for item in previous:
        identity = _identity(item, key)
        if identity is not None:
            before[identity] = item
    now: dict[Any, Any] = {}
    for item in current:
        identity = _identity(item, key)
        if identity is not None:
            now[identity] = item

    change_set = ChangeSet()
    for identity, item in now.items():
        if identity not in before:
            change_set.added.append(item)
        elif item != before[identity] and _canonical(item) != _canonical(before[identity]):
            change_set.replaced.append(item)
    change_set.removed = [item for identity, item in before.items() if identity not in now]
    return change_set


def reproduces_order(change_set: ChangeSet, previous: Sequence[Any], current: Sequence[Any], key: str) -> bool:
    """Whether a client that drops the removed items and appends the added ones ends up in the order of ``current``."""
    removed = {_identity(item, key) for item in change_set.removed}
    applied = [_identity(item, key) for item in previous if _identity(item, key) not in removed]
    applied.extend(_identity(item, key) for item in change_set.added)
    return applied == [_identity(item, key) for item in current]


class ChangeSetShaper:
    """Shapes the successive query results of one subscription according to its transfer mode.

    >>> shaper = ChangeSetShaper(TransferMode.DELTA, ordered=False)
    >>> shaper.shape({"isSuccess": True, "data": [{"id": 1}]})["data"]
    [{'id': 1}]
    >>> shaper.shape({"isSuccess": True, "data": [{"id": 1}, {"id": 2}]})["changeSet"]["added"]
    [{'id': 2}]
    """

    def __init__(self, mode: TransferMode, *, ordered: bool, identity_key: str | None = None) -> None:
        self.mode = mode
        self.ordered = ordered
        self.identity_key = identity_key
        self._previous: list[Any] | None = None

    def shape(self, wire: dict[str, Any]) -> dict[str, Any]:
        """The wire result to send for the next emission. ``wire`` is a query result envelope; it is not modified."""
        items = wire.get("data")
        if not wire.get("isSuccess") or not isinstance(items, list):
            return wire
        previous = self._previous
        self._previous = items
        key = identity_key_of(items, self.identity_key) or identity_key_of(previous or [], self.identity_key)
        if key is None or self.mode is TransferMode.FULL:
            return wire
        if previous is None:
            if self.mode is TransferMode.DELTA:
                return wire
            return {**wire, "changeSet": ChangeSet(added=list(items)).to_wire()}

        change_set = compute_change_set(previous, items, key)
        if self.mode is TransferMode.DEFAULT:
            return {**wire, "changeSet": change_set.to_wire()}
        if self.ordered and not reproduces_order(change_set, previous, items, key):
            return wire
        shaped = {k: v for k, v in wire.items() if k != "data"}
        shaped["changeSet"] = change_set.to_wire()
        return shaped
