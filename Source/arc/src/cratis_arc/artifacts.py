# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Declaring commands, read models and queries.

A command is a Pydantic model with a ``handle`` method::

    @command
    class RegisterAuthor(BaseModel):
        \"\"\"Registers a new author.\"\"\"

        name: str = Field(min_length=2, max_length=50)

        def handle(self) -> AuthorRegistered:
            return AuthorRegistered(name=self.name)

A read model declares its queries as functions in its body::

    @read_model
    class Author(BaseModel):
        id: AuthorId
        name: str

        @query
        def all_authors(authors: Collection[Author]) -> list[Author]: ...

        @query
        def observe_all(authors: Collection[Author]) -> Observable[list[Author]]: ...

Arc reads these declarations when the application starts (and when ``cratis-arc build`` runs); nothing is
parsed from source.
"""

from __future__ import annotations

import inspect
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar, overload

from .role import Role, role_name

__all__ = [
    "AuthorizationOptions",
    "CommandOptions",
    "QueryFunction",
    "QueryOptions",
    "ReadModelOptions",
    "allow_anonymous",
    "authorize",
    "command",
    "observable_query",
    "query",
    "read_model",
    "registered_commands",
    "registered_queries",
    "registered_read_models",
    "roles",
]

C = TypeVar("C", bound=type)
F = TypeVar("F", bound=Callable[..., Any])

Policy = Callable[..., Any]


@dataclass
class AuthorizationOptions:
    """Who may run an artifact: anonymous, authenticated, one of some roles, and/or a policy."""

    roles: tuple[str, ...] = ()
    allow_anonymous: bool = False
    authenticated: bool = False
    policies: tuple[Policy, ...] = ()

    def merged(self, other: AuthorizationOptions) -> AuthorizationOptions:
        return AuthorizationOptions(
            roles=tuple(dict.fromkeys(self.roles + other.roles)),
            allow_anonymous=self.allow_anonymous or other.allow_anonymous,
            authenticated=self.authenticated or other.authenticated,
            policies=self.policies + other.policies,
        )


@dataclass
class CommandOptions:
    id: str | None = None
    route: str | None = None
    namespace: str | None = None
    authorization: AuthorizationOptions = field(default_factory=AuthorizationOptions)
    treat_warnings_as_errors: bool = False
    event_source_id: str | None = None


@dataclass
class ReadModelOptions:
    id: str | None = None
    namespace: str | None = None
    authorization: AuthorizationOptions = field(default_factory=AuthorizationOptions)
    consumes: tuple[Any, ...] = ()


@dataclass
class QueryOptions:
    name: str | None = None
    route: str | None = None
    observable: bool | None = None
    authorization: AuthorizationOptions = field(default_factory=AuthorizationOptions)
    http_method: Literal["GET", "QUERY", "both"] = "both"
    treat_warnings_as_errors: bool = False


_COMMANDS: list[type] = []
_READ_MODELS: list[type] = []
_QUERIES: list[QueryFunction] = []


def _authorization_of(target: Any) -> AuthorizationOptions:
    existing = getattr(target, "__arc_authorization__", None)
    return existing if isinstance(existing, AuthorizationOptions) else AuthorizationOptions()


def _set_authorization(target: Any, options: AuthorizationOptions) -> Any:
    holder = target.__func__ if isinstance(target, staticmethod) and not isinstance(target, QueryFunction) else target
    if isinstance(holder, QueryFunction):
        holder.options.authorization = holder.options.authorization.merged(options)
        return target
    holder.__arc_authorization__ = _authorization_of(holder).merged(options)  # type: ignore[union-attr]
    # Written above @command or @read_model, the declaration has already captured its authorization: merge into it,
    # so the order of the decorators never leaves an artifact open.
    declared = getattr(holder, "__dict__", {})
    for key in ("__arc_command__", "__arc_read_model__"):
        artifact = declared.get(key)
        if artifact is not None:
            artifact.authorization = artifact.authorization.merged(options)
    return target


@overload
def command(cls: C, /) -> C: ...
@overload
def command(
    *,
    id: str | None = None,
    route: str | None = None,
    namespace: str | None = None,
    roles: Sequence[str] = (),
    allow_anonymous: bool = False,
    authorize: Policy | Sequence[Policy] | None = None,
    treat_warnings_as_errors: bool = False,
    event_source_id: str | None = None,
) -> Callable[[C], C]: ...


def command(
    cls: C | None = None,
    /,
    *,
    id: str | None = None,
    route: str | None = None,
    namespace: str | None = None,
    roles: Sequence[str] = (),
    allow_anonymous: bool = False,
    authorize: Policy | Sequence[Policy] | None = None,
    treat_warnings_as_errors: bool = False,
    event_source_id: str | None = None,
) -> C | Callable[[C], C]:
    """Declare a Pydantic model (or dataclass) with a ``handle`` method as a command.

    Args:
        id: A stable identifier for the event model and structure; defaults to the class name.
        route: An explicit route, preserved exactly, instead of the conventional one.
        namespace: A dotted namespace instead of the one derived from the module.
        roles: The caller needs one of these roles.
        allow_anonymous: Allow callers without an authenticated principal.
        authorize: One or more policies, ``(context) -> bool | str``; a string is the failure reason.
        treat_warnings_as_errors: Warnings block the command, as errors do.
        event_source_id: The field the Chronicle integration uses as event source id, when no field is marked
            ``key=True``.
    """

    def decorate(target: C) -> C:
        if not callable(getattr(target, "handle", None)):
            raise TypeError(f"Command '{target.__qualname__}' needs a 'handle' method")
        policies = tuple(authorize) if isinstance(authorize, Sequence) else ((authorize,) if authorize else ())
        authorization = _authorization_of(target).merged(
            AuthorizationOptions(roles=tuple(roles), allow_anonymous=allow_anonymous, policies=policies)
        )
        target.__arc_command__ = CommandOptions(  # type: ignore[attr-defined]
            id=id,
            route=route,
            namespace=namespace,
            authorization=authorization,
            treat_warnings_as_errors=treat_warnings_as_errors,
            event_source_id=event_source_id,
        )
        if target not in _COMMANDS:
            _COMMANDS.append(target)
        return target

    return decorate(cls) if cls is not None else decorate


@overload
def read_model(cls: C, /) -> C: ...
@overload
def read_model(
    *,
    id: str | None = None,
    namespace: str | None = None,
    roles: Sequence[str] = (),
    allow_anonymous: bool = False,
    authorize: Policy | Sequence[Policy] | None = None,
    consumes: Sequence[Any] = (),
) -> Callable[[C], C]: ...


def read_model(
    cls: C | None = None,
    /,
    *,
    id: str | None = None,
    namespace: str | None = None,
    roles: Sequence[str] = (),
    allow_anonymous: bool = False,
    authorize: Policy | Sequence[Policy] | None = None,
    consumes: Sequence[Any] = (),
) -> C | Callable[[C], C]:
    """Declare a read model. Its ``@query`` functions become queries; its authorization applies to all of them.

    Args:
        consumes: Event types the read model is built from, for the event model, when the integration cannot
            find them itself.
    """

    def decorate(target: C) -> C:
        policies = tuple(authorize) if isinstance(authorize, Sequence) else ((authorize,) if authorize else ())
        authorization = _authorization_of(target).merged(
            AuthorizationOptions(roles=tuple(roles), allow_anonymous=allow_anonymous, policies=policies)
        )
        target.__arc_read_model__ = ReadModelOptions(  # type: ignore[attr-defined]
            id=id, namespace=namespace, authorization=authorization, consumes=tuple(consumes)
        )
        if target not in _READ_MODELS:
            _READ_MODELS.append(target)
        return target

    return decorate(cls) if cls is not None else decorate


class QueryFunction(staticmethod):  # type: ignore[type-arg]
    """A query: a function declared with :func:`query`. Behaves as a static method of its read model."""

    def __init__(self, function: Callable[..., Any], options: QueryOptions) -> None:
        super().__init__(function)
        self.function = function
        self.options = options
        self.owner: type | None = None
        self.module = function.__module__
        authorization = getattr(function, "__arc_authorization__", None)
        if isinstance(authorization, AuthorizationOptions):
            self.options.authorization = self.options.authorization.merged(authorization)
        self.__doc__ = function.__doc__
        self.__name__ = function.__name__
        self.__arc_availability__ = getattr(function, "__arc_availability__", None)

    def __set_name__(self, owner: type, name: str) -> None:
        self.owner = owner

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.function(*args, **kwargs)


def _query(
    function: Any,
    *,
    name: str | None,
    route: str | None,
    observable: bool | None,
    roles: Sequence[str],
    allow_anonymous: bool,
    authorize: Policy | Sequence[Policy] | None,
    http_method: Literal["GET", "QUERY", "both"],
) -> QueryFunction:
    if isinstance(function, (staticmethod, classmethod)):
        function = function.__func__
    policies = tuple(authorize) if isinstance(authorize, Sequence) else ((authorize,) if authorize else ())
    options = QueryOptions(
        name=name,
        route=route,
        observable=observable,
        authorization=AuthorizationOptions(roles=tuple(roles), allow_anonymous=allow_anonymous, policies=policies),
        http_method=http_method,
    )
    wrapped = QueryFunction(function, options)
    _QUERIES.append(wrapped)
    return wrapped


def query(
    function: Any = None,
    /,
    *,
    name: str | None = None,
    route: str | None = None,
    roles: Sequence[str] = (),
    allow_anonymous: bool = False,
    authorize: Policy | Sequence[Policy] | None = None,
    http_method: Literal["GET", "QUERY", "both"] = "both",
) -> Any:
    """Declare a query: in the body of a ``@read_model`` class, or at module level.

    The function's value-typed parameters (``str``, ``int``, ``UUID``, concepts, enums...) are the query's
    arguments; any other parameter is resolved as a service. A return annotation of ``Observable[T]`` makes it an
    observable query. A module-level query belongs to the read model its return annotation names.
    """

    def decorate(target: Any) -> QueryFunction:
        return _query(
            target,
            name=name,
            route=route,
            observable=None,
            roles=roles,
            allow_anonymous=allow_anonymous,
            authorize=authorize,
            http_method=http_method,
        )

    return decorate(function) if function is not None else decorate


def observable_query(
    function: Any = None,
    /,
    *,
    name: str | None = None,
    route: str | None = None,
    roles: Sequence[str] = (),
    allow_anonymous: bool = False,
    authorize: Policy | Sequence[Policy] | None = None,
) -> Any:
    """Declare an observable query explicitly, for a function whose return annotation does not say so."""

    def decorate(target: Any) -> QueryFunction:
        return _query(
            target,
            name=name,
            route=route,
            observable=True,
            roles=roles,
            allow_anonymous=allow_anonymous,
            authorize=authorize,
            http_method="both",
        )

    return decorate(function) if function is not None else decorate


def roles(*names: str | type[Role]) -> Callable[[F], F]:
    """Require one of ``names`` to run a command, a read model's queries or one query.

    A role is its name, or a :class:`~cratis_arc.Role` type: ``@roles(Maintainer)``.
    """
    resolved = tuple(role_name(name) for name in names)
    return lambda target: _set_authorization(target, AuthorizationOptions(roles=resolved))  # type: ignore[no-any-return]


def allow_anonymous(target: F) -> F:
    """Allow callers without an authenticated principal."""
    return _set_authorization(target, AuthorizationOptions(allow_anonymous=True))  # type: ignore[no-any-return]


def authorize(*policies: Policy) -> Callable[[F], F]:
    """Require an authenticated caller, and that every policy allows the operation.

    A policy is ``(context: ArcContext) -> bool | str | None`` (sync or async); ``False`` or a string denies, the
    string being the authorization failure reason.
    """
    return lambda target: _set_authorization(  # type: ignore[no-any-return]
        target, AuthorizationOptions(authenticated=True, policies=policies)
    )


def registered_commands() -> list[type]:
    return list(_COMMANDS)


def registered_read_models() -> list[type]:
    return list(_READ_MODELS)


def registered_queries() -> list[QueryFunction]:
    return list(_QUERIES)


def module_of(target: Any) -> str:
    module = getattr(target, "__module__", "") or ""
    return module if module != "__main__" else _main_module_name()


def _main_module_name() -> str:
    main = sys.modules.get("__main__")
    spec = getattr(main, "__spec__", None)
    return spec.name if spec is not None else "__main__"


def doc_summary(target: Any) -> str:
    """The first line of a docstring, or empty."""
    raw = target.__dict__.get("__doc__") if isinstance(target, type) else getattr(target, "__doc__", None)
    doc = inspect.cleandoc(raw) if isinstance(raw, str) else ""
    if not doc:
        return ""
    return doc.strip().split("\n\n")[0].replace("\n", " ").strip()
