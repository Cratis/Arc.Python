# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Reading read models in a rehearsal or a branch: its own read models on top of production's.

Chronicle keeps the read models of a rehearsal and of a branch next to production's, in the same database, with a
suffix: the ``accounts`` collection of ``Staging`` is ``accounts~staging``, of a branch of production
``accounts~{branch}`` and of a branch of ``Staging`` ``accounts~staging~{branch}``. Each holds only the instances it
changed, created or removed, and Chronicle records what it removed, its *tombstones*, with its event store:

* a rehearsal: ``branch-tombstones`` in its own database, ``{database}+es+{namespace}~{rehearsal}``;
* a branch of production: ``branch-tombstones~{branch}`` in ``{database}+es+{namespace}``;
* a branch of a rehearsal: ``branch-tombstones~{branch}`` in the rehearsal's database.

A tombstone locator receives a :class:`TombstoneLayer`, both the layer's suffix as text and the overlay layer itself.

A read through a :class:`~cratis_arc.rehearsals.ReadModelOverlay` runs as one aggregation on production's
collection, as Arc on .NET does: production's documents less those any layer removed (for a branch of production
only those production last changed at or before the fork point), unioned with each layer's (``$unionWith``) less what
nearer layers removed, one document per ``_id`` with the nearest layer first (``$group``). The query's filter, sort,
skip and limit apply after that, so pages and counts see what the rehearsal or branch sees.
"""

from __future__ import annotations

import datetime as dt
import decimal
import types
import typing
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, get_args, get_origin

from cratis_arc.concepts import concept_primitive, is_concept
from cratis_arc.context import is_default_tenant
from cratis_arc.rehearsals.overlays import OVERLAY_SEPARATOR, ReadModelOverlay, ReadModelOverlayLayer

from .codec import id_field, stored_fields, to_bson

if TYPE_CHECKING:
    from .extension import MongoDB
    from .naming import NamingPolicy

__all__ = [
    "DEFAULT_NAMESPACE",
    "LAST_HANDLED_EVENT_SEQUENCE_NUMBER_FIELD",
    "LAYER_FIELD",
    "SEPARATOR",
    "TOMBSTONES_COLLECTION",
    "ReadModelOverlay",
    "ReadModelOverlayLayer",
    "TombstoneLayer",
    "TombstoneLocation",
    "TombstoneLocator",
    "chronicle_tombstones",
    "overlay_ids",
    "overlay_stages",
]

SEPARATOR = OVERLAY_SEPARATOR
"""Separates a collection, a namespace or a database from the rehearsal or branch it belongs to."""
TOMBSTONES_COLLECTION = "branch-tombstones"
"""The collection Chronicle keeps the tombstones of a rehearsal in; a branch's is suffixed with the branch."""
DEFAULT_NAMESPACE = "Default"
"""Chronicle's namespace of the default tenant."""
LAYER_FIELD = "__cratisOverlayLayer"
LAST_HANDLED_EVENT_SEQUENCE_NUMBER_FIELD = "__lastHandledEventSequenceNumber"
"""Where Chronicle keeps the sequence number of the last event that changed a read model."""
_DOCUMENT_FIELD = "__cratisOverlayDocument"


@dataclass(frozen=True)
class TombstoneLocation:
    """Where the tombstones of an overlay layer are: a database and a collection, on the tenant's client."""

    database: str
    collection: str = TOMBSTONES_COLLECTION


class TombstoneLayer(str, ReadModelOverlayLayer):
    """The overlay layer as a locator receives it: its suffix as text and the ``ReadModelOverlayLayer``.

    For a rehearsal alone, the text is its lowercased name, as locators received before branches.
    """

    def __new__(cls, rehearsal: str | None = None, branch: str | None = None) -> TombstoneLayer:
        return super().__new__(cls, ReadModelOverlayLayer(rehearsal, branch).suffix)

    def __init__(self, rehearsal: str | None = None, branch: str | None = None) -> None:
        ReadModelOverlayLayer.__init__(self, rehearsal, branch)

    @classmethod
    def of(cls, layer: ReadModelOverlayLayer) -> TombstoneLayer:
        """Adapt an overlay layer for a tombstone locator."""
        return layer if isinstance(layer, cls) else cls(layer.rehearsal, layer.branch)


TombstoneLocator = Callable[[str | None, TombstoneLayer, "MongoDB"], TombstoneLocation | None]
"""``(tenant, layer, mongodb) -> location``: where the tombstones of an overlay layer are for ``tenant`` (``None`` for
the default tenant), or ``None`` when nothing is hidden. A :class:`TombstoneLayer` works as text for pre-v1.5
rehearsal-name callbacks and as a ``ReadModelOverlayLayer`` for callbacks that also handle branches."""


def chronicle_tombstones(tenant: str | None, layer: ReadModelOverlayLayer | str, mongodb: MongoDB) -> TombstoneLocation:
    """Where Chronicle keeps them: ``branch-tombstones`` (``branch-tombstones~{branch}`` for a branch) in the event
    store database of the layer: ``{database}+es+{namespace}``, or ``{database}+es+{namespace}~{rehearsal}`` for a
    rehearsal and a branch of a rehearsal.

    ``{database}`` is the database of the default tenant, the name of the event store, and ``{namespace}`` is the
    tenant, ``Default`` for the default tenant. ``layer`` may be the lowercased name of a rehearsal; a
    :class:`TombstoneLayer` is used as is.
    """
    if not isinstance(layer, ReadModelOverlayLayer):
        layer = ReadModelOverlayLayer(rehearsal=layer)
    namespace = DEFAULT_NAMESPACE if is_default_tenant(tenant) else str(tenant)
    return TombstoneLocation(
        f"{mongodb.database}+es+{layer.event_store_namespace(namespace)}",
        layer.event_store_name(TOMBSTONES_COLLECTION),
    )


def overlay_stages(
    collection: str, overlay: ReadModelOverlay, removed: Sequence[Iterable[Any]]
) -> list[dict[str, Any]]:
    """The aggregation stages that read production's ``collection`` through ``overlay``, to be followed by those of
    the query. ``removed`` are the ``_id`` values each layer removed, in the order of the layers."""
    layers = len(overlay.layers)
    removed = [list(r) for r in removed]
    stages: list[dict[str, Any]] = [*_without(value for r in removed[:layers] for value in r)]
    if overlay.fork_point is not None:
        stages.append(
            {
                "$match": {
                    "$or": [
                        {LAST_HANDLED_EVENT_SEQUENCE_NUMBER_FIELD: {"$exists": False}},
                        {LAST_HANDLED_EVENT_SEQUENCE_NUMBER_FIELD: {"$lte": overlay.fork_point}},
                    ]
                }
            }
        )
    stages.append({"$set": {LAYER_FIELD: layers}})
    for layer in range(layers):
        pipeline = [*_without(value for r in removed[:layer] for value in r), {"$set": {LAYER_FIELD: layer}}]
        stages.append({"$unionWith": {"coll": overlay.apply(collection, layer), "pipeline": pipeline}})
    stages.append({"$sort": {"_id": 1, LAYER_FIELD: 1}})
    stages.append({"$group": {"_id": "$_id", _DOCUMENT_FIELD: {"$first": "$$ROOT"}}})
    stages.append({"$replaceWith": f"${_DOCUMENT_FIELD}"})
    stages.append({"$unset": LAYER_FIELD})
    return stages


def _without(ids: Iterable[Any]) -> list[dict[str, Any]]:
    hidden = list(_distinct(ids))
    return [{"$match": {"_id": {"$nin": hidden}}}] if hidden else []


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
