# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Writes slices as Cratis Screenplay text: what the explorer's Source tab shows.

Modules, features and slices hold the events, commands, read models, queries and reactions the application
declares. It states what the code states and nothing more: no handler bodies, no authorization or validation
messages.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from ..naming import camel
from ..types import FieldInfo, TypeShape, fields_of, is_model

if TYPE_CHECKING:
    from .builder import ModelEvent, Slice
    from .documents import FeatureNode

__all__ = ["emit"]

_SLICE_TYPES = {0: "StateChange", 1: "StateView", 2: "Automation"}
_TYPES = {
    "integer": "Int",
    "number": "Decimal",
    "boolean": "Bool",
    "uuid": "Uuid",
    "datetime": "DateTime",
    "date": "Date",
}


def emit(modules: list[tuple[str, list[FeatureNode]]]) -> str:
    """Screenplay text for ``[(module, [feature node])]``. A read model is declared once; later views query it."""
    writer = _Writer()
    for index, (name, nodes) in enumerate(modules):
        if index:
            writer.lines.append("")
        writer.line(0, f"module {_ident(name)}")
        for node in nodes:
            writer.feature(node, 1)
    return "\n".join(writer.lines) + "\n" if writer.lines else ""


class _Writer:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.declared: set[int] = set()

    def line(self, depth: int, text: str) -> None:
        self.lines.append("  " * depth + text)

    def feature(self, node: FeatureNode, depth: int) -> None:
        if not node.name:
            for item in node.slices:
                self.slice(item, depth)
            return
        self.line(depth, f"feature {_ident(node.name)}")
        for item in node.slices:
            self.slice(item, depth + 1)
        for child in node.children:
            self.feature(child, depth + 1)

    def slice(self, item: Slice, depth: int) -> None:
        self.line(depth, f"slice {_SLICE_TYPES[item.type]} {_ident(item.name)}")
        self.description(item.description, depth + 1)
        for event in item.events:
            self.event(event, depth + 1)
        if item.type == 0:
            for command in item.commands:
                self.command(item, command, item.events, depth + 1)
        elif item.type == 1:
            self.view(item, depth + 1)
        else:
            for command in item.commands:
                self.command(item, command, item.events, depth + 1)
            for reactor in item.reactors:
                self.reaction(item, reactor, depth + 1)

    def description(self, text: str | None, depth: int) -> None:
        if text:
            escaped = re.sub(r"\s+", " ", text.replace("\\", "\\\\").replace('"', '\\"'))
            self.line(depth, f'description "{escaped}"')

    def event(self, event: ModelEvent, depth: int) -> None:
        self.line(depth, f"event {_ident(event.name)}")
        properties = event.schema.get("properties") or {}
        for name in sorted(properties):
            self.line(depth + 1, f"{_property(name)} {_schema_type(properties[name])}")

    def command(self, item: Slice, command: Any, events: list[ModelEvent], depth: int) -> None:
        self.line(depth, f"command {_ident(item.display_name(command))}")
        self.description(command.doc, depth + 1)
        key: FieldInfo | None = command.key_field
        for f in command.fields:
            is_key = key is not None and f.name == key.name
            optional = "" if f.required or is_key else " optional"
            identifier = " identifier" if is_key else ""
            self.line(depth + 1, f"{_property(f.name)} {_type(f.shape)}{optional}{identifier}")
        for event in events:
            self.line(depth + 1, f"produces {_ident(event.name)}")
            if key is not None:
                self.line(depth + 2, f"for {_property(key.name)}")

    def view(self, item: Slice, depth: int) -> None:
        model_name = _ident(item.model_name or "")
        if item.model is not None and id(item.model) not in self.declared:
            self.declared.add(id(item.model))
            self.line(depth, f"readmodel {model_name}")
            for f in fields_of(item.model) if is_model(item.model) else []:
                optional = " optional" if f.shape.nullable else ""
                self.line(depth + 1, f"{_property(f.name)} {_type(f.shape)}{optional}")
        returns = model_name if item.model is not None else "String"
        for query in item.queries:
            observable = "observable " if query.is_observable else ""
            many = "[]" if query.is_enumerable else ""
            self.line(depth, f"query {_ident(query.name)} => {observable}{returns}{many}")
            for parameter in query.parameters:
                self.line(depth + 1, f"filter {parameter.wire_name} {_type(parameter.shape)} optional")

    def reaction(self, item: Slice, reactor: Any, depth: int) -> None:
        self.line(depth, f"reaction {_ident(item.display_name(reactor))}")
        for index, event in enumerate(item.external):
            self.line(depth + 1, f"when {_ident(event.name)}")
            if index:
                continue
            for command in item.commands:
                self.line(depth + 2, f"invokes {_ident(item.display_name(command))}")
                key = command.key_field
                if key is not None:
                    self.line(depth + 3, f"{_property(key.name)} = $eventSourceId")


def _type(shape: TypeShape) -> str:
    if shape.kind == "list":
        return (_type(shape.element) if shape.element else "String") + "[]"
    return _TYPES.get(shape.kind, "String")


def _schema_type(schema: dict[str, Any]) -> str:
    kind = schema.get("type")
    if kind == "array":
        return _schema_type(schema.get("items") or {}) + "[]"
    if kind == "string":
        return {"uuid": "Uuid", "date-time": "DateTime", "date": "Date"}.get(schema.get("format", ""), "String")
    return {"integer": "Int", "number": "Decimal", "boolean": "Bool"}.get(str(kind), "String")


def _property(name: str) -> str:
    """A name the Screenplay language accepts."""
    return re.sub(r"[^A-Za-z0-9_]", "", camel(name))


def _ident(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "", name)
