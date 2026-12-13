# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Reading read models in a rehearsal: the rehearsal's own read models on top of production's.

Chronicle keeps the read models of a rehearsal next to production's, in the same database, with the rehearsal's
lowercased name as a suffix: the ``accounts`` collection of ``Staging`` is ``accounts~staging``. The rehearsal holds
only the instances it changed, created or removed, and Chronicle records what it removed, its *tombstones*, in
``branch-tombstones`` in the rehearsal's own event store database, ``{database}+es+{namespace}~{rehearsal}``.

A read in a rehearsal runs as one aggregation on production's collection, as Arc on .NET does: production's documents
less those the rehearsal removed, unioned with the rehearsal's (``$unionWith``), one document per ``_id`` with the
rehearsal's first (``$group``). The query's filter, sort, skip and limit apply after that, so pages and counts see
what the rehearsal sees.
"""

from __future__ import annotations

import datetime as dt
import decimal
import types
import typing
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, get_args, get_origin

from cratis_arc.concepts import concept_primitive, is_concept
from cratis_arc.context import is_default_tenant

from .codec import id_field, stored_fields, to_bson

if TYPE_CHECKING:
    from .extension import MongoDB
    from .naming import NamingPolicy

__all__ = [
    "DEFAULT_NAMESPACE",
    "LAYER_FIELD",
    "SEPARATOR",
    "TOMBSTONES_COLLECTION",
    "ReadModelOverlay",
    "TombstoneLocation",
    "TombstoneLocator",
    "chronicle_tombstones",
    "overlay_ids",
    "overlay_stages",
]

SEPARATOR = "~"
"""Separates a collection, a namespace or a database from the rehearsal it belongs to."""
TOMBSTONES_COLLECTION = "branch-tombstones"
"""The collection Chronicle keeps the tombstones of a rehearsal in."""
DEFAULT_NAMESPACE = "Default"
"""Chronicle's namespace of the default tenant."""
LAYER_FIELD = "__cratisOverlayLayer"
_DOCUMENT_FIELD = "__cratisOverlayDocument"


@dataclass(frozen=True)
class TombstoneLocation:
    """Where the tombstones of a rehearsal are: a database and a collection, on the tenant's client."""

    database: str
    collection: str = TOMBSTONES_COLLECTION


TombstoneLocator = Callable[[str | None, str, "MongoDB"], TombstoneLocation | None]
"""``(tenant, rehearsal, mongodb) -> location``: where the tombstones of ``rehearsal`` (its lowercased name) are for
``tenant`` (``None`` for the default tenant), or ``None`` when nothing is hidden."""


def chronicle_tombstones(tenant: str | None, rehearsal: str, mongodb: MongoDB) -> TombstoneLocation:
    """Where Chronicle keeps them: ``branch-tombstones`` in ``{database}+es+{namespace}~{rehearsal}``.

    ``{database}`` is the database of the default tenant, the name of the event store, and ``{namespace}`` is the
    tenant, ``Default`` for the default tenant.
    """
    namespace = DEFAULT_NAMESPACE if is_default_tenant(tenant) else str(tenant)
    return TombstoneLocation(f"{mongodb.database}+es+{namespace}{SEPARATOR}{rehearsal}")


@dataclass(frozen=True)
class ReadModelOverlay:
    """The rehearsal a read reads through: its lowercased (physical) name."""

    rehearsal: str

    def collection(self, name: str) -> str:
        """The rehearsal's collection of production's ``name``."""
        return f"{name}{SEPARATOR}{self.rehearsal}"


def overlay_stages(collection: str, overlay: ReadModelOverlay, removed: Iterable[Any]) -> list[dict[str, Any]]:
    """The aggregation stages that read production's ``collection`` through ``overlay``, to be followed by those of
    the query. ``removed`` are the ``_id`` values the rehearsal removed."""
    stages: list[dict[str, Any]] = []
    hidden = list(_distinct(removed))
    if hidden:
        stages.append({"$match": {"_id": {"$nin": hidden}}})
    stages.append({"$set": {LAYER_FIELD: 1}})
    stages.append({"$unionWith": {"coll": overlay.collection(collection), "pipeline": [{"$set": {LAYER_FIELD: 0}}]}})
    stages.append({"$sort": {"_id": 1, LAYER_FIELD: 1}})
    stages.append({"$group": {"_id": "$_id", _DOCUMENT_FIELD: {"$first": "$$ROOT"}}})
    stages.append({"$replaceWith": f"${_DOCUMENT_FIELD}"})
    stages.append({"$unset": LAYER_FIELD})
    return stages


def _distinct(values: Iterable[Any]) -> Iterable[Any]:
    seen: list[Any] = []
    for value in values:
        if not any(type(value) is type(other) and value == other for other in seen):
            seen.append(value)
            yield value


def overlay_ids(document_type: type, keys: Iterable[str], policy: NamingPolicy) -> list[Any]:
    """The ``_id`` values documents of ``document_type`` store for the canonical keys of tombstones.

    Chronicle records a key as invariant text: a UUID in lowercase, a number in its invariant form and a string as it
    is. Each key is parsed into the type of the id field and converted as it is stored; the text itself is kept too,
    which covers string ids and anything that does not parse.
    """
    annotation = _id_annotation(document_type, policy)
    ids: list[Any] = []
    for key in keys:
        ids.append(key)
        parsed = _parse(annotation, key) if annotation is not None else _parse(uuid.UUID, key)
        if parsed is not None:
            ids.append(to_bson(parsed, policy))
    return list(_distinct(ids))


def _id_annotation(document_type: type, policy: NamingPolicy) -> Any:
    try:
        identifier = id_field(document_type)
        return next((f.annotation for f in stored_fields(document_type, policy) if f.name == identifier), None)
    except (TypeError, KeyError):
        return None


def _parse(annotation: Any, key: str) -> Any:
    origin = get_origin(annotation)
    if origin is typing.Annotated:
        return _parse(get_args(annotation)[0], key)
    if origin in (typing.Union, types.UnionType):
        for option in (a for a in get_args(annotation) if a is not type(None)):
            parsed = _parse(option, key)
            if parsed is not None:
                return parsed
        return None
    if not isinstance(annotation, type):
        return None
    if is_concept(annotation):
        return _parse(concept_primitive(annotation), key)
    try:
        if annotation is uuid.UUID:
            return uuid.UUID(key)
        if annotation is bool:
            return None
        if issubclass(annotation, int):
            return int(key)
        if issubclass(annotation, float):
            return float(key)
        if issubclass(annotation, decimal.Decimal):
            return decimal.Decimal(key)
        if issubclass(annotation, dt.datetime):
            return dt.datetime.fromisoformat(key)
    except (ValueError, decimal.InvalidOperation):
        return None
    return None
