# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Service resolution by type annotation, for command handlers, validators, providers and queries."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol, get_args, get_origin

from .types import resolved_signature

if TYPE_CHECKING:
    from .context import ArcContext

__all__ = ["Deferred", "ServiceResolver", "Services", "UnresolvedDependencyError", "invoke"]

Lifetime = Literal["singleton", "scoped", "transient"]


class UnresolvedDependencyError(LookupError):
    """A handler asked for something no registration or resolver can provide."""

    def __init__(self, annotation: Any, parameter: str = "") -> None:
        self.annotation = annotation
        self.parameter = parameter
        name = getattr(annotation, "__name__", repr(annotation))
        super().__init__(f"Nothing provides '{name}'" + (f" for parameter '{parameter}'" if parameter else ""))


class ServiceResolver(Protocol):
    """Resolves annotations an integration owns, such as a tenant-scoped MongoDB collection.

    Return :data:`Services.NOT_RESOLVED` for an annotation the resolver does not own.
    """

    def __call__(self, annotation: Any, context: ArcContext) -> Any: ...


@dataclass(frozen=True)
class Deferred:
    """A resolution a resolver can only complete asynchronously, such as reading a read model from a store.

    A resolver returns ``Deferred(lambda: fetch(...))``; :func:`invoke` awaits it before calling the handler, validator,
    ``provide`` or query that asked for it. Synchronous resolution (:meth:`Services.resolve`) returns it as is.
    """

    resolve: Callable[[], Awaitable[Any]]


@dataclass
class _Registration:
    lifetime: Lifetime
    factory: Callable[..., Any] | None
    instance: Any = None
    has_instance: bool = False


class Services:
    """A small container: register by type, resolve by annotation.

    >>> services = Services()
    >>> services.add_singleton(str, "hello")
    """

    NOT_RESOLVED: Any = object()

    def __init__(self) -> None:
        self._registrations: dict[Any, _Registration] = {}
        self._resolvers: list[ServiceResolver] = []

    def add_singleton(self, service: Any, instance: Any = None, *, factory: Callable[..., Any] | None = None) -> None:
        if instance is None and factory is None:
            factory = service
        self._registrations[service] = _Registration("singleton", factory, instance, has_instance=instance is not None)

    def add_scoped(self, service: Any, factory: Callable[..., Any] | None = None) -> None:
        """A service created once per operation (command or query execution)."""
        self._registrations[service] = _Registration("scoped", factory or service)

    def add_transient(self, service: Any, factory: Callable[..., Any] | None = None) -> None:
        self._registrations[service] = _Registration("transient", factory or service)

    def add_resolver(self, resolver: ServiceResolver) -> None:
        """Add a resolver consulted, in order, for annotations without a registration."""
        self._resolvers.append(resolver)

    def is_registered(self, annotation: Any) -> bool:
        return annotation in self._registrations or (get_origin(annotation) in self._registrations)

    def resolve(self, annotation: Any, context: ArcContext) -> Any:
        """Resolve ``annotation`` for ``context`` or raise :class:`UnresolvedDependencyError`."""
        value = self.try_resolve(annotation, context)
        if value is Services.NOT_RESOLVED:
            raise UnresolvedDependencyError(annotation)
        return value

    def try_resolve(self, annotation: Any, context: ArcContext) -> Any:
        from .context import ArcContext, Principal, QueryContext

        if annotation is ArcContext:
            return context
        if annotation is Principal:
            return context.principal
        if annotation is QueryContext:
            return context.query or QueryContext()
        if annotation is Services:
            return self
        from .application import Arc

        if annotation is Arc:
            return context.arc

        registration = self._registrations.get(annotation)
        if registration is not None:
            return self._from_registration(annotation, registration, context)
        rehearsal_scoped = _rehearsal_scoped(annotation, context)
        if rehearsal_scoped is not Services.NOT_RESOLVED:
            return rehearsal_scoped
        for resolver in self._resolvers:
            value = resolver(annotation, context)
            if value is not Services.NOT_RESOLVED:
                return value
        return Services.NOT_RESOLVED

    def _from_registration(self, key: Any, registration: _Registration, context: ArcContext) -> Any:
        if registration.lifetime == "singleton":
            if not registration.has_instance:
                registration.instance = self._construct(registration.factory, context)
                registration.has_instance = True
            return registration.instance
        if registration.lifetime == "scoped":
            scope = context.items.setdefault("__services__", {})
            if key not in scope:
                scope[key] = self._construct(registration.factory, context)
            return scope[key]
        return self._construct(registration.factory, context)

    def _construct(self, factory: Callable[..., Any] | None, context: ArcContext) -> Any:
        assert factory is not None
        try:
            signature, hints = resolved_signature(factory)
        except (TypeError, ValueError):
            return factory()
        kwargs: dict[str, Any] = {}
        for name, parameter in signature.parameters.items():
            if parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue
            annotation = hints.get(name, parameter.annotation)
            if annotation is inspect.Parameter.empty:
                if parameter.default is not inspect.Parameter.empty:
                    continue
                raise UnresolvedDependencyError(annotation, name)
            value = self.try_resolve(annotation, context)
            if value is Services.NOT_RESOLVED:
                if parameter.default is not inspect.Parameter.empty:
                    continue
                raise UnresolvedDependencyError(annotation, name)
            kwargs[name] = value
        return factory(**kwargs)


def _rehearsal_scoped(annotation: Any, context: ArcContext) -> Any:
    """The rehearsal the operation runs in, the configuration, and services kept per rehearsal."""
    from .rehearsals.configuration import PerRehearsal, RehearsalConfiguration
    from .rehearsals.model import RehearsalContext
    from .rehearsals.resolution import rehearsal_of

    if annotation is RehearsalContext:
        return rehearsal_of(context)
    if annotation is RehearsalConfiguration:
        return context.arc.configuration
    per_rehearsal = context.arc.per_rehearsal_services
    if not per_rehearsal:
        return Services.NOT_RESOLVED
    if get_origin(annotation) is PerRehearsal:
        arguments = get_args(annotation)
        if arguments and arguments[0] in per_rehearsal:
            return per_rehearsal[arguments[0]]
        return Services.NOT_RESOLVED
    try:
        registered = per_rehearsal.get(annotation)
    except TypeError:  # an unhashable annotation
        return Services.NOT_RESOLVED
    if registered is None:
        return Services.NOT_RESOLVED
    return registered.for_rehearsal(rehearsal_of(context).name)


async def invoke(
    function: Callable[..., Any],
    context: ArcContext,
    provided: dict[str, Any] | None = None,
    by_type: dict[Any, Any] | None = None,
    *,
    command: Any = None,
) -> Any:
    """Call ``function`` with its parameters resolved: by name from ``provided``, by type from ``by_type``, else
    from the services of the context. Awaits the result when it is awaitable.

    ``command`` is the ``CommandContext`` of the command whose function this is; resolvers see it through
    :func:`~cratis_arc.context.current_command_context` while the parameters are resolved, never in the body.
    """
    if command is None:
        kwargs = await _resolve_parameters(function, context, provided or {}, by_type or {})
    else:
        from .context import close_command_scope, open_command_scope

        opened = open_command_scope(command)
        try:
            kwargs = await _resolve_parameters(function, context, provided or {}, by_type or {})
        finally:
            close_command_scope(opened)
    result = function(**kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


async def _resolve_parameters(
    function: Callable[..., Any], context: ArcContext, provided: dict[str, Any], by_type: dict[Any, Any]
) -> dict[str, Any]:
    signature, hints = resolved_signature(function)
    kwargs: dict[str, Any] = {}
    for name, parameter in signature.parameters.items():
        if parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if name in provided:
            kwargs[name] = provided[name]
            continue
        annotation = hints.get(name, parameter.annotation)
        if annotation in by_type:
            kwargs[name] = by_type[annotation]
            continue
        if annotation is inspect.Parameter.empty:
            if parameter.default is inspect.Parameter.empty:
                raise UnresolvedDependencyError(annotation, name)
            continue
        value = context.arc.services.try_resolve(annotation, context)
        if isinstance(value, Deferred):
            value = await value.resolve()
        if value is Services.NOT_RESOLVED:
            if parameter.default is not inspect.Parameter.empty:
                continue
            raise UnresolvedDependencyError(annotation, name)
        kwargs[name] = value
    return kwargs


Factory = Callable[..., Any | Awaitable[Any]]
