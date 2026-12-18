# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Descriptors: what Arc knows about each command, read model and query, built once from the declarations.

Routing, introspection, proxy generation, the structure, availability and the event model all read these.
"""

from __future__ import annotations

import collections.abc
import inspect
import typing
from dataclasses import dataclass, field
from typing import Any, get_args, get_origin

from .artifacts import (
    AuthorizationOptions,
    CommandOptions,
    QueryFunction,
    QueryOptions,
    ReadModelOptions,
    doc_summary,
    module_of,
)
from .caller_identity import CallerIdentityParameter, caller_identity_of
from .naming import camel, kebab, namespace_segments, pascal
from .observable import Observable
from .types import FieldInfo, TypeShape, fields_of, is_model, is_value_type, resolved_signature, shape_of

__all__ = [
    "CommandDescriptor",
    "QueryDescriptor",
    "QueryParameter",
    "ReadModelDescriptor",
    "RouteOptions",
    "SliceLocation",
    "describe_command",
    "describe_query",
    "describe_read_model",
]


@dataclass(frozen=True)
class RouteOptions:
    route_prefix: str = "api"
    segments_to_skip: int = 1


@dataclass(frozen=True)
class SliceLocation:
    """Where an artifact sits: module, feature (dotted for sub-features) and slice."""

    module: str = ""
    feature: str = ""
    slice: str = ""

    @classmethod
    def of(cls, namespace: list[str], segments_to_skip: int) -> SliceLocation:
        parts = namespace[segments_to_skip:]
        if not parts:
            return cls()
        if len(parts) == 1:
            return cls("", "", parts[0])
        if len(parts) == 2:
            return cls("", parts[0], parts[1])
        return cls(parts[0], ".".join(parts[1:-1]), parts[-1])


def _route(namespace: list[str], name: str, options: RouteOptions) -> str:
    segments = [kebab(s) for s in namespace[options.segments_to_skip :]] + [kebab(name)]
    prefix = options.route_prefix.strip("/")
    return "/" + "/".join([p for p in [prefix] if p] + segments)


def _namespace(target: Any, override: str | None, name: str) -> list[str]:
    if override:
        return [s for s in override.split(".") if s]
    return namespace_segments(module_of(target), name)


@dataclass
class CommandDescriptor:
    type: type
    name: str
    id: str | None
    namespace: list[str]
    route: str
    doc: str
    fields: list[FieldInfo]
    options: CommandOptions
    response: TypeShape | None
    handle: Any
    has_provide: bool = False

    @property
    def authorization(self) -> AuthorizationOptions:
        return self.options.authorization

    @property
    def full_name(self) -> str:
        return ".".join([*self.namespace, self.name])

    @property
    def key_field(self) -> FieldInfo | None:
        for f in self.fields:
            if f.is_key:
                return f
        if self.options.event_source_id:
            for f in self.fields:
                if f.name == self.options.event_source_id:
                    return f
        return None

    def location(self, segments_to_skip: int) -> SliceLocation:
        return SliceLocation.of(self.namespace, segments_to_skip)

    @property
    def availability(self) -> Any:
        return getattr(self.type, "__arc_availability__", None)


@dataclass
class QueryParameter:
    name: str
    wire_name: str
    shape: TypeShape
    required: bool
    annotation: Any


@dataclass
class QueryDescriptor:
    name: str
    function: Any
    read_model: ReadModelDescriptor | None
    model: Any
    namespace: list[str]
    route: str
    doc: str
    parameters: list[QueryParameter]
    is_enumerable: bool
    is_observable: bool
    options: QueryOptions
    container: str
    result_shape: TypeShape
    availability: Any = None
    caller_identity: list[CallerIdentityParameter] = field(default_factory=list)
    """The parameters filled from the caller's identity. They are not in :attr:`parameters`."""

    @property
    def fully_qualified_name(self) -> str:
        return f"{self.container}.{self.name}"

    @property
    def authorization(self) -> AuthorizationOptions:
        base = self.read_model.options.authorization if self.read_model else AuthorizationOptions()
        return base.merged(self.options.authorization)

    def location(self, segments_to_skip: int) -> SliceLocation:
        return SliceLocation.of(self.namespace, segments_to_skip)


@dataclass
class ReadModelDescriptor:
    type: type
    name: str
    id: str | None
    namespace: list[str]
    doc: str
    fields: list[FieldInfo]
    options: ReadModelOptions
    queries: list[QueryDescriptor] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        return ".".join([*self.namespace, self.name])

    @property
    def availability(self) -> Any:
        return getattr(self.type, "__arc_availability__", None)

    def location(self, segments_to_skip: int) -> SliceLocation:
        return SliceLocation.of(self.namespace, segments_to_skip)


def describe_command(cls: type, routes: RouteOptions) -> CommandDescriptor:
    options: CommandOptions = cls.__arc_command__  # type: ignore[attr-defined]
    name = cls.__name__
    namespace = _namespace(cls, options.namespace, name)
    handle = cls.handle  # type: ignore[attr-defined]
    _, hints = resolved_signature(handle)
    returned = hints.get("return")
    response = _response_shape(returned)
    return CommandDescriptor(
        type=cls,
        name=name,
        id=options.id,
        namespace=namespace,
        route=options.route or _route(namespace, name, routes),
        doc=doc_summary(cls),
        fields=fields_of(cls),
        options=options,
        response=response,
        handle=handle,
        has_provide=callable(getattr(cls, "provide", None)),
    )


def _response_shape(returned: Any) -> TypeShape | None:
    """The response a command returns to the caller, leaving out events (anything the integrations handle)."""
    if returned is None or returned is type(None) or returned is inspect.Signature.empty:
        return None
    from .responses import is_handled_type

    origin = get_origin(returned)
    if origin is tuple:
        candidates = [a for a in get_args(returned) if a is not Ellipsis and not is_handled_type(a)]
        return shape_of(candidates[0]) if candidates else None
    if is_handled_type(returned):
        return None
    shape = shape_of(returned)
    if shape.kind == "list" and shape.element is not None and is_handled_type(shape.element.type):
        return None
    if shape.kind == "any" and not shape.nullable:
        return None
    return shape


def describe_read_model(cls: type) -> ReadModelDescriptor:
    options: ReadModelOptions = cls.__arc_read_model__  # type: ignore[attr-defined]
    name = cls.__name__
    return ReadModelDescriptor(
        type=cls,
        name=name,
        id=options.id,
        namespace=_namespace(cls, options.namespace, name),
        doc=doc_summary(cls),
        fields=fields_of(cls) if is_model(cls) else [],
        options=options,
    )


_OBSERVABLE_ORIGINS = (collections.abc.AsyncIterator, collections.abc.AsyncGenerator, collections.abc.AsyncIterable)


def _unwrap_return(returned: Any) -> tuple[Any, bool]:
    """The value type of a query and whether it is observable."""
    origin = get_origin(returned)
    if origin is not None and isinstance(origin, type) and issubclass(origin, Observable):
        args = get_args(returned)
        return (args[0] if args else Any), True
    if isinstance(returned, type) and issubclass(returned, Observable):
        return Any, True
    if origin in _OBSERVABLE_ORIGINS or origin in (typing.AsyncIterator, typing.AsyncGenerator):
        args = get_args(returned)
        return (args[0] if args else Any), True
    if origin in (collections.abc.Awaitable, collections.abc.Coroutine):
        args = get_args(returned)
        return (args[-1] if args else Any), False
    return returned, False


def describe_query(
    function: QueryFunction,
    read_models: dict[type, ReadModelDescriptor],
    routes: RouteOptions,
) -> QueryDescriptor:
    raw = function.function
    signature, hints = resolved_signature(raw)
    returned = hints.get("return", Any)
    value_type, observable = _unwrap_return(returned)
    if function.options.observable is not None:
        observable = function.options.observable or observable
    if inspect.isasyncgenfunction(raw):
        observable = True
    shape = shape_of(value_type)
    model = shape.leaf.type if shape.leaf.kind == "model" else None

    owner = function.owner
    read_model = read_models.get(owner) if owner is not None else None
    if read_model is None and model is not None:
        read_model = read_models.get(model)

    name = function.options.name or pascal(raw.__name__)
    if owner is not None:
        namespace = read_model.namespace if read_model else namespace_segments(module_of(owner), owner.__name__)
        container = ".".join([*namespace, owner.__name__])
    else:
        namespace = namespace_segments(function.module, name)
        container = ".".join(namespace)

    parameters: list[QueryParameter] = []
    caller_identity: list[CallerIdentityParameter] = []
    for pname, parameter in signature.parameters.items():
        annotation = hints.get(pname, parameter.annotation)
        part = caller_identity_of(annotation, name, pname)
        if part is not None:
            caller_identity.append(CallerIdentityParameter(pname, part))
            continue
        if annotation is inspect.Parameter.empty or not is_value_type(annotation):
            continue
        pshape = shape_of(annotation)
        parameters.append(
            QueryParameter(
                name=pname,
                wire_name=camel(pname),
                shape=pshape,
                required=parameter.default is inspect.Parameter.empty and not pshape.nullable,
                annotation=annotation,
            )
        )

    descriptor = QueryDescriptor(
        name=name,
        function=raw,
        read_model=read_model,
        model=model,
        namespace=namespace,
        route=function.options.route or _route(namespace, raw.__name__, routes),
        doc=doc_summary(raw),
        parameters=parameters,
        is_enumerable=shape.kind == "list",
        is_observable=observable,
        options=function.options,
        container=container,
        result_shape=shape,
        availability=function.__arc_availability__,
        caller_identity=caller_identity,
    )
    if read_model is not None:
        read_model.queries.append(descriptor)
    return descriptor
