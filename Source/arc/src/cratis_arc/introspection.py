# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The discovery catalogs: ``/.cratis/commands``, ``/.cratis/queries`` and ``/.cratis/identity-details/schema``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .types import object_schema, shape_of

if TYPE_CHECKING:
    from .application import Arc

__all__ = ["commands_catalog", "identity_details_schema", "queries_catalog"]


def _namespace(arc: Arc, namespace: list[str]) -> str:
    return ".".join(namespace[arc.options.segments_to_skip :])


def commands_catalog(arc: Arc) -> list[dict[str, Any]]:
    arc.build()
    return [
        {
            "name": d.name,
            "namespace": _namespace(arc, d.namespace),
            "route": d.route,
            "type": d.full_name,
            "documentationSummary": d.doc,
            "payloadSchema": object_schema(d.fields),
        }
        for d in arc.commands
    ]


def queries_catalog(arc: Arc) -> list[dict[str, Any]]:
    arc.build()
    catalog = []
    for q in arc.queries:
        from .naming import camel

        catalog.append(
            {
                "name": q.name,
                "namespace": _namespace(arc, q.namespace),
                "route": q.route,
                "type": q.read_model.full_name if q.read_model else q.container,
                "fullyQualifiedName": q.fully_qualified_name,
                "documentationSummary": q.doc,
                "argumentsSchema": {
                    "type": "object",
                    "properties": {camel(p.name): p.shape.json_schema() for p in q.parameters},
                    "required": [camel(p.name) for p in q.parameters if p.required],
                },
            }
        )
    return catalog


def identity_details_schema(arc: Arc) -> dict[str, Any]:
    arc.build()
    provider = arc.identity_provider
    if provider is None or provider.details_type is None:
        return {}
    shape = shape_of(provider.details_type)
    return shape.json_schema() if shape.kind in ("model", "map") else {}
