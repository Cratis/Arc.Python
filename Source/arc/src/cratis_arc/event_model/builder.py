# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Builds the slices of an application's event model from its descriptors and what integrations contribute.

Artifacts are grouped into slices by their namespace after ``segments_to_skip``, the rule Arc uses for routes and
proxy folders: ``(module, feature, slice)``, fewer than three segments filling the deepest parts first. A slice with a
command is a state change, one with a read model, reducer or projection a state view, and one with only a reactor an
automation. A command's events come from its ``handle`` return annotation.
"""

from __future__ import annotations

import collections.abc
import inspect
import types
import typing
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, get_args, get_origin

from ..artifacts import doc_summary, module_of
from ..descriptors import CommandDescriptor, QueryDescriptor, ReadModelDescriptor, SliceLocation
from ..naming import DisplayStyle, display, namespace_segments
from ..responses import is_handled_type
from ..results import Result
from ..types import fields_of, is_model, object_schema, resolved_signature
from .contributions import EventTypeContribution, ProjectionContribution, ReactorContribution, contributions_of

if TYPE_CHECKING:
    from ..application import Arc

__all__ = [
    "AUTOMATION",
    "STATE_CHANGE",
    "STATE_VIEW",
    "BuiltModel",
    "ModelEvent",
    "Slice",
    "build",
    "events_of_annotation",
]

STATE_CHANGE = 0
STATE_VIEW = 1
AUTOMATION = 2

Key = tuple[str, str, str]


@dataclass
class ModelEvent:
    """An event as the model draws it: its display name, id, schema and the slice that owns it."""

    type: Any
    name: str
    event_type: str
    tags: tuple[str, ...]
    schema: dict[str, Any]
    location: Key
    owner: Key | None = None


@dataclass
class Slice:
    """A slice of the model: a state change, state view or automation."""

    key: Key
    type: int
    description: str = ""
    commands: list[CommandDescriptor] = field(default_factory=list)
    read_models: list[ReadModelDescriptor] = field(default_factory=list)
    reactors: list[ReactorContribution] = field(default_factory=list)
    model: Any = None
    queries: list[QueryDescriptor] = field(default_factory=list)
    events: list[ModelEvent] = field(default_factory=list)
    external: list[ModelEvent] = field(default_factory=list)
    names: dict[int, str] = field(default_factory=dict)

    @property
    def module(self) -> str:
        return self.key[0]

    @property
    def feature(self) -> str:
        return self.key[1]

    @property
    def name(self) -> str:
        return self.key[2]

    @property
    def path(self) -> list[str]:
        """The feature path: features and sub-features."""
        return self.feature.split(".") if self.feature else []

    @property
    def label(self) -> str:
        return "/".join(p for p in self.key if p)

    def display_name(self, target: Any) -> str:
        """The display name of a command, read model or reactor of this slice."""
        fallback = getattr(target, "name", None) or getattr(target, "__name__", None) or str(target)
        return self.names.get(id(target), str(fallback))

    @property
    def model_name(self) -> str | None:
        if self.model is None:
            return None
        for descriptor in self.read_models:
            if descriptor.type is self.model:
                return self.display_name(descriptor)
        return str(getattr(self.model, "__name__", self.model))


@dataclass
class BuiltModel:
    """The slices of an application in reading order, its name and what is missing from the model."""

    name: str
    slices: list[Slice]
    problems: list[str]
    style: DisplayStyle = "pascal_case"


# -- events of a command ---------------------------------------------------------------------------------------

_SEQUENCES = (
    list,
    tuple,
    set,
    frozenset,
    collections.abc.Sequence,
    collections.abc.Iterable,
    collections.abc.Iterator,
    collections.abc.Collection,
    collections.abc.Set,
)
_AWAITABLES = (collections.abc.Awaitable, collections.abc.Coroutine)


def events_of_annotation(annotation: Any, known: set[Any] | frozenset[Any] = frozenset()) -> list[Any]:
    """The event types an annotation names: an event, ``list[E]``, tuples, ``Result[E, ...]`` and unions.

    A type is an event when a response value handler claims it (:func:`cratis_arc.responses.is_handled_type`) or an
    integration contributed it as an event type (``known``).
    """
    found: list[Any] = []
    _collect(annotation, known, found)
    return list(dict.fromkeys(found))


def _collect(annotation: Any, known: set[Any] | frozenset[Any], found: list[Any]) -> None:
    if annotation is None or annotation is type(None) or annotation is inspect.Signature.empty:
        return
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is typing.Annotated:
        _collect(args[0], known, found)
        return
    if origin is typing.Union or origin is types.UnionType:
        for arg in args:
            _collect(arg, known, found)
        return
    if origin is not None and isinstance(origin, type) and issubclass(origin, Result):
        if args:
            _collect(args[0], known, found)
        return
    if origin in _AWAITABLES:
        if args:
            _collect(args[-1], known, found)
        return
    if origin in _SEQUENCES or (isinstance(origin, type) and issubclass(origin, (list, tuple, set, frozenset))):
        for arg in args:
            if arg is not Ellipsis:
                _collect(arg, known, found)
        return
    if origin is None and (annotation in known or (isinstance(annotation, type) and is_handled_type(annotation))):
        found.append(annotation)


def _appended(command: CommandDescriptor, known: set[Any], extra: dict[type, list[Any]]) -> list[Any]:
    _, hints = resolved_signature(command.handle)
    return list(dict.fromkeys(events_of_annotation(hints.get("return"), known) + list(extra.get(command.type, []))))


# -- building ---------------------------------------------------------------------------------------------------


@dataclass
class _Group:
    commands: list[CommandDescriptor] = field(default_factory=list)
    read_models: list[ReadModelDescriptor] = field(default_factory=list)
    reactors: list[ReactorContribution] = field(default_factory=list)
    projections: list[ProjectionContribution] = field(default_factory=list)
    events: list[Any] = field(default_factory=list)


def _location(target: Any, namespace: str | None, skip: int) -> Key:
    name = getattr(target, "__name__", "")
    segments = [s for s in namespace.split(".") if s] if namespace else namespace_segments(module_of(target), name)
    location = SliceLocation.of(segments, skip)
    return (location.module, location.feature, location.slice)


class _Builder:
    def __init__(self, arc: Arc) -> None:
        self.arc = arc.build()
        # Read models Arc itself serves (such as availability's) are not part of the application's model.
        self.read_models = [r for r in self.arc.read_models if not getattr(r.type, "__arc_built_in__", False)]
        self.skip = arc.options.segments_to_skip
        self.style: DisplayStyle = arc.options.display_names
        contribution = contributions_of(arc)
        self.contribution = contribution
        self.event_types: dict[Any, EventTypeContribution] = {e.type: e for e in contribution.event_types}
        self.appends = {k: list(v) for k, v in contribution.appends.items()}
        self.known = set(self.event_types)
        self.appended: dict[type, list[Any]] = {
            c.type: _appended(c, self.known, self.appends) for c in self.arc.commands
        }
        self.read_model_descriptors = {r.type: r for r in self.read_models}

    def all_events(self) -> list[Any]:
        events: list[Any] = list(self.event_types)
        for appended in self.appended.values():
            events.extend(appended)
        for reactor in self.contribution.reactors:
            events.extend(reactor.handles)
            events.extend(reactor.emits)
        for projection in self.contribution.projections:
            events.extend(projection.consumes)
        for descriptor in self.read_models:
            events.extend(descriptor.options.consumes)
        return list(dict.fromkeys(events))

    def event(self, event_type: Any) -> ModelEvent:
        declared = self.event_types.get(event_type)
        identifier = declared.id if declared else getattr(event_type, "__name__", str(event_type))
        schema = declared.schema if declared and declared.schema is not None else _schema(event_type)
        location = _location(event_type, None, self.skip)
        return ModelEvent(
            type=event_type,
            name=display(identifier, self.style),
            event_type=identifier,
            tags=tuple(declared.tags) if declared else (),
            schema=schema,
            location=location,
            owner=location,
        )

    def events(self, event_types: list[Any]) -> list[ModelEvent]:
        return [self.event(e) for e in dict.fromkeys(event_types)]

    def groups(self) -> dict[Key, _Group]:
        groups: dict[Key, _Group] = {}

        def group(key: Key) -> _Group:
            return groups.setdefault(key, _Group())

        for command in self.arc.commands:
            group(_location_of(command, self.skip)).commands.append(command)
        for read_model in self.read_models:
            group(_location_of(read_model, self.skip)).read_models.append(read_model)
        for reactor in self.contribution.reactors:
            group(_location(reactor.type, reactor.namespace, self.skip)).reactors.append(reactor)
        for projection in self.contribution.projections:
            group(_location(projection.type, projection.namespace, self.skip)).projections.append(projection)
        for event_type in self.all_events():
            group(_location(event_type, None, self.skip)).events.append(event_type)
        return groups

    def slice(self, key: Key, group: _Group) -> Slice | None:
        commands, reactors = group.commands, group.reactors
        owned = group.events
        if commands and reactors:
            handles = _unique(e for r in reactors for e in r.handles)
            appended = _unique(e for c in commands for e in self.appended[c.type])
            return self.make(
                key,
                AUTOMATION,
                commands=commands,
                reactors=reactors,
                events=self.events([e for e in _unique([*appended, *owned]) if e not in handles]),
                external=self.events(handles),
            )
        if commands:
            appended = _unique(e for c in commands for e in self.appended[c.type])
            return self.make(key, STATE_CHANGE, commands=commands, events=self.events(_unique([*appended, *owned])))
        if group.read_models or group.projections:
            consumed = _unique(e for p in group.projections for e in p.consumes)
            return self.make(
                key,
                STATE_VIEW,
                read_models=group.read_models,
                model=_model_of(group),
                events=self.events(owned),
                external=self.events([e for e in consumed if e not in owned]),
                queries=[q for r in group.read_models for q in r.queries],
            )
        if reactors:
            handles = _unique(e for r in reactors for e in r.handles)
            emitted = _unique(e for r in reactors for e in r.emits)
            return self.make(
                key,
                AUTOMATION,
                reactors=reactors,
                events=self.events([e for e in _unique([*emitted, *owned]) if e not in handles]),
                external=self.events(handles),
            )
        return None

    def make(self, key: Key, slice_type: int, **values: Any) -> Slice:
        made = Slice(key=key, type=slice_type, **values)
        for command in made.commands:
            made.names[id(command)] = display(command.id, self.style) if command.id else command.name
        for read_model in made.read_models:
            made.names[id(read_model)] = display(read_model.id, self.style) if read_model.id else read_model.name
        for reactor in made.reactors:
            made.names[id(reactor)] = display(reactor.id, self.style) if reactor.id else reactor.type.__name__
        made.description = _description(made)
        return made

    def add_model_events(self, slices: list[Slice]) -> None:
        """A view consumes what the projections of its model consume, and what its read model declares."""
        by_model: dict[Any, list[Any]] = {}
        for projection in self.contribution.projections:
            by_model.setdefault(projection.read_model, []).extend(projection.consumes)
        for made in slices:
            if made.type != STATE_VIEW:
                continue
            declared = [e for r in made.read_models for e in r.options.consumes]
            inherited = by_model.get(made.model, [])
            have = {e.type for e in [*made.events, *made.external]}
            missing = [e for e in _unique([*declared, *inherited]) if e not in have]
            made.external.extend(self.events(missing))

    def build(self) -> BuiltModel:
        from .order import sort
        from .validation import check

        slices = [s for key, group in self.groups().items() if (s := self.slice(key, group)) is not None]
        self.add_model_events(slices)
        _assign_owners(slices)
        ordered = sort(slices)
        return BuiltModel(name=self.arc.name, slices=ordered, problems=check(ordered), style=self.style)


def build(arc: Arc) -> BuiltModel:
    """The slices of ``arc`` in reading order, with the problems of the model."""
    return _Builder(arc).build()


def _location_of(descriptor: CommandDescriptor | ReadModelDescriptor, skip: int) -> Key:
    location = descriptor.location(skip)
    return (location.module, location.feature, location.slice)


def _unique(items: Any) -> list[Any]:
    return list(dict.fromkeys(items))


def _model_of(group: _Group) -> Any:
    for projection in group.projections:
        if projection.kind == "reducer":
            return projection.read_model
    for projection in group.projections:
        return projection.read_model
    return group.read_models[0].type if group.read_models else None


def _description(made: Slice) -> str:
    if made.reactors:
        reactor = made.reactors[0]
        return reactor.doc if reactor.doc is not None else doc_summary(reactor.type)
    if made.commands:
        return made.commands[0].doc
    if made.read_models:
        return made.read_models[0].doc
    return ""


def _schema(event_type: Any) -> dict[str, Any]:
    if is_model(event_type):
        return object_schema(fields_of(event_type))
    return {"type": "object"}


def _assign_owners(slices: list[Slice]) -> None:
    """An event belongs to the slice whose command appends it (or that holds its class); others point there.

    A state change beats an automation and a view, and among those the slice that holds the event class beats one
    that only appends it.
    """
    owners: dict[str, tuple[tuple[int, int], Key]] = {}
    for made in slices:
        for event in made.events:
            rank = (0 if made.type == STATE_CHANGE else 1, 0 if event.owner == made.key else 1)
            candidate = (rank, made.key)
            current = owners.get(event.event_type)
            if current is None or candidate < current:
                owners[event.event_type] = candidate

    def fix(event: ModelEvent) -> ModelEvent:
        owner = owners.get(event.event_type)
        event.owner = owner[1] if owner else None
        return event

    for made in slices:
        events = [fix(e) for e in made.events]
        external = [fix(e) for e in made.external]
        theirs: list[ModelEvent] = []
        if made.type == STATE_VIEW:
            theirs = [e for e in events if e.owner != made.key]
            events = [e for e in events if e.owner == made.key]
        seen: set[str] = set()
        made.events = events
        made.external = []
        for event in [*external, *theirs]:
            if event.event_type not in seen:
                seen.add(event.event_type)
                made.external.append(event)
