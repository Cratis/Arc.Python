# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Turns the slices of a built model into the documents the explorer lists.

One document for the whole application (kind ``assembly``, the root the C# explorer also opens on), one per module
and one per feature at every depth. Each carries the event model the board draws (the public ``@cratis/event-models``
document) and its Screenplay source.
"""

from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass, field
from typing import Any

from ..naming import camel
from ..types import TypeShape, fields_of, is_model, object_schema
from .builder import AUTOMATION, STATE_VIEW, BuiltModel, Key, ModelEvent, Slice
from .screenplay import emit

__all__ = ["Document", "FeatureNode", "build_documents", "guid"]


@dataclass
class FeatureNode:
    """A feature with its own slices and its sub-features. The unnamed node holds slices without a feature."""

    name: str
    slices: list[Slice] = field(default_factory=list)
    children: list[FeatureNode] = field(default_factory=list)


Modules = list[tuple[str, list[FeatureNode]]]


@dataclass
class Document:
    """A document of the explorer: catalog entry, board model and Screenplay source."""

    id: str
    title: str
    namespace: str
    kind: str
    parent_id: str | None
    model: dict[str, Any]
    source: str


def build_documents(built: BuiltModel, project_id: str) -> list[Document]:
    """The documents of a built application, root first."""
    modules = _by_module(built.slices, built.name)
    documents = [_document(project_id, built.name, "", "assembly", None, built.name, modules)]
    for module, features in modules:
        documents.append(
            _document(f"{project_id}.{module}", module, module, "module", project_id, module, [(module, features)])
        )
    for module, features in modules:
        documents.extend(_feature_documents(features, f"{project_id}.{module}", module, module, []))
    return documents


def _feature_documents(
    nodes: list[FeatureNode], parent_id: str, module: str, namespace: str, path: list[str]
) -> list[Document]:
    documents: list[Document] = []
    for node in nodes:
        if not node.name:
            continue
        identifier = f"{parent_id}.{node.name}"
        ns = f"{namespace}.{node.name}"
        documents.append(
            _document(identifier, node.name, ns, "feature", parent_id, node.name, [(module, [node])], path)
        )
        documents.extend(_feature_documents(node.children, identifier, module, ns, [*path, node.name]))
    return documents


def _by_module(slices: list[Slice], app_name: str) -> Modules:
    names = list(dict.fromkeys(s.module or app_name for s in slices))
    return [(name, _nodes([s for s in slices if (s.module or app_name) == name], 0)) for name in names]


def _nodes(slices: list[Slice], depth: int) -> list[FeatureNode]:
    own = [s for s in slices if len(s.path) == depth]
    deeper = [s for s in slices if len(s.path) > depth]
    children: list[FeatureNode] = []
    for name in dict.fromkeys(s.path[depth] for s in deeper):
        group = [s for s in deeper if s.path[depth] == name]
        children.append(
            FeatureNode(
                name=name,
                slices=[s for s in group if len(s.path) == depth + 1],
                children=_nodes([s for s in group if len(s.path) > depth + 1], depth + 1),
            )
        )
    if depth == 0 and own:
        return [FeatureNode(name="", slices=own), *children]
    return children


def _document(
    identifier: str,
    title: str,
    namespace: str,
    kind: str,
    parent: str | None,
    name: str,
    modules: Modules,
    path: list[str] | None = None,
) -> Document:
    scoped = _within_scope(modules)
    return Document(
        id=identifier,
        title=title,
        namespace=namespace,
        kind=kind,
        parent_id=parent,
        model={
            "eventModel": _event_model(identifier, name, scoped, path or []),
            "errors": [],
            "warnings": [],
            "success": True,
        },
        source=emit(modules),
    )


def _within_scope(modules: Modules) -> Modules:
    """A document draws only its own slices: an event produced outside it keeps its name and loses the link."""
    keys = {s.key for _, nodes in modules for s in _slices_of(nodes)}

    def cut(event: ModelEvent) -> ModelEvent:
        if event.owner is None or event.owner in keys:
            return event
        return ModelEvent(event.type, event.name, event.event_type, event.tags, event.schema, event.location, None)

    def scope(nodes: list[FeatureNode]) -> list[FeatureNode]:
        result = []
        for node in nodes:
            slices = []
            for item in node.slices:
                scoped = copy.copy(item)
                scoped.events = [cut(e) for e in item.events]
                scoped.external = [cut(e) for e in item.external]
                slices.append(scoped)
            result.append(FeatureNode(node.name, slices, scope(node.children)))
        return result

    return [(module, scope(nodes)) for module, nodes in modules]


def _slices_of(nodes: list[FeatureNode]) -> list[Slice]:
    return [s for n in nodes for s in [*n.slices, *_slices_of(n.children)]]


# -- the board --------------------------------------------------------------------------------------------------


def _event_model(identifier: str, name: str, modules: Modules, path: list[str]) -> dict[str, Any]:
    return {
        "id": guid(identifier, "model"),
        "name": name,
        "collections": [
            {
                "id": guid(identifier, "collection"),
                "position": {"x": 0, "y": 0},
                "modules": [
                    {
                        "id": guid(identifier, module, "module"),
                        "name": module,
                        "features": [_feature_json(module, node, path) for node in nodes],
                        "collapsed": False,
                        "sortOrder": index,
                        "commentCount": 0,
                    }
                    for index, (module, nodes) in enumerate(modules)
                ],
                "actors": [],
            }
        ],
        "stickyNotes": [],
        "links": [],
    }


def _feature_json(module: str, node: FeatureNode, path: list[str]) -> dict[str, Any]:
    path = [*path, node.name] if node.name else path
    return {
        "id": guid(module, ".".join(path), "feature"),
        "name": node.name or module,
        "subFeatures": [_feature_json(module, child, path) for child in node.children],
        "slices": [_slice_json(item, index) for index, item in enumerate(node.slices)],
        "collapsed": False,
        "rowCollapsed": False,
        "enabled": True,
        "commentCount": 0,
    }


def _slice_json(item: Slice, index: int) -> dict[str, Any]:
    # Slice-level ids do not depend on the document, so an event is the same event in every document.
    seed = item.key
    result: dict[str, Any] = {
        "id": guid(*seed, "slice"),
        "name": item.name,
        "sliceType": item.type,
        "description": item.description,
        "status": 0,
        "collapsed": False,
        "sortOrder": index,
        "externalEvents": [_external_json(seed, e) for e in item.external] if item.type == AUTOMATION else [],
        "events": _events_json(seed, item),
        "queries": [_query_json(seed, q) for q in item.queries],
        "actors": [],
        "specifications": [],
        "commentCount": 0,
    }
    if item.commands:
        command = item.commands[0]
        name = item.display_name(command)
        result["command"] = {
            "id": guid(*seed, "command", name),
            "name": name,
            "schema": object_schema(command.fields),
            "stateSchema": {"type": "object"},
            "logicDescription": command.doc,
            "rules": _rules(command),
        }
    if item.model is not None:
        name = item.model_name or ""
        result["readModel"] = {
            "id": guid(*seed, "readModel", name),
            "name": name,
            "schema": object_schema(fields_of(item.model)) if is_model(item.model) else {"type": "object"},
            "materializes": True,
        }
    if item.type == AUTOMATION:
        trigger = item.external[0] if item.external else None
        if trigger is not None and trigger.owner is not None:
            result["automationTrigger"] = {"type": 1, "description": "", "eventId": _event_guid(trigger.owner, trigger)}
        elif item.external:
            result["automationTrigger"] = {"type": 3, "description": ""}
    return result


def _events_json(seed: Key, item: Slice) -> list[dict[str, Any]]:
    """What a view consumes is drawn as events of the slice, each pointing at its source: that connects slices."""
    events = [_event_json(seed, e) for e in item.events]
    if item.type == STATE_VIEW:
        events.extend(_consumed_json(seed, e) for e in item.external)
    return events


def _event_guid(owner: Key, event: ModelEvent) -> str:
    return guid(*owner, "event", event.name)


def _link(json: dict[str, Any], event: ModelEvent) -> dict[str, Any]:
    if event.owner is not None:
        json["sourceEventId"] = _event_guid(event.owner, event)
    return json


def _event_json(seed: Key, event: ModelEvent) -> dict[str, Any]:
    json = {
        "id": guid(*seed, "event", event.name),
        "name": event.name,
        "schema": event.schema,
        "tags": list(event.tags),
    }
    return json if event.owner == seed else _link(json, event)


def _consumed_json(seed: Key, event: ModelEvent) -> dict[str, Any]:
    json = {
        "id": guid(*seed, "consumed", event.name),
        "name": event.name,
        "schema": event.schema,
        "tags": list(event.tags),
    }
    return _link(json, event)


def _external_json(seed: Key, event: ModelEvent) -> dict[str, Any]:
    return _link({"id": guid(*seed, "external", event.name), "name": event.name}, event)


def _query_json(seed: Key, query: Any) -> dict[str, Any]:
    return {
        "id": guid(*seed, "query", query.name),
        "name": query.name,
        "parameters": [{"name": p.wire_name, "type": _parameter_type(p.shape)} for p in query.parameters],
    }


# text 0, number 1, boolean 2, date 3, time 4, unique id 5
_PARAMETER_TYPES = {"integer": 1, "number": 1, "boolean": 2, "date": 3, "datetime": 3, "time": 4, "uuid": 5}


def _parameter_type(shape: TypeShape) -> int:
    return _PARAMETER_TYPES.get(shape.kind, 0)


_RULES = {
    "min_length": "minLength",
    "max_length": "maxLength",
    "pattern": "matches",
    "ge": "greaterThanOrEqual",
    "le": "lessThanOrEqual",
    "gt": "greaterThan",
    "lt": "lessThan",
}


def _rules(command: Any) -> list[dict[str, Any]]:
    rules = []
    for f in command.fields:
        kinds = [_RULES[name] for name in f.constraints if name in _RULES]
        if kinds:
            rules.append({"propertyName": camel(f.name), "rules": [{"ruleType": k, "errorMessage": ""} for k in kinds]})
    return rules


def guid(*parts: Any) -> str:
    """A stable GUID from the identity of a thing, so reloading the page draws the same board."""
    digest = hashlib.md5("\u0000".join(str(p) for p in parts).encode(), usedforsecurity=False).hexdigest()
    return f"{digest[:8]}-{digest[8:12]}-{digest[12:16]}-{digest[16:20]}-{digest[20:]}"
