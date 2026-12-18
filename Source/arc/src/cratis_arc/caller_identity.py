# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Query parameters filled from the identity of the caller, never from the request."""

from __future__ import annotations

import enum
import typing
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .context import Principal
from .naming import camel


class CallerIdentity(enum.Enum):
    """The part of the caller's identity a query parameter is filled from.

    Mark a ``str`` parameter of a query: ``user_id: Annotated[str, CallerIdentity.ID]``. The value comes from the
    authenticated principal only; a value for it in the request is ignored.
    """

    ID = "id"
    """The ``sub`` claim."""

    USER_NAME = "user_name"
    """The ``preferred_username`` claim, else the name of the principal."""


@dataclass(frozen=True)
class CallerIdentityParameter:
    """A query parameter filled from the caller's identity. It is not a query argument."""

    name: str
    part: CallerIdentity

    @property
    def request_names(self) -> frozenset[str]:
        """The casefolded names a request could send the parameter under."""
        return frozenset({self.name.casefold(), camel(self.name).casefold()})


RESERVED_QUERY_KEYS = frozenset(
    {"page", "pagesize", "sortby", "sortdirection", "waitforfirstresult", "waitforfirstresulttimeout"}
)
"""The query-string keys the host reads before a query sees its arguments, lowercase."""

DENIED_REASON = "The caller has no identity for the query"
"""Why a caller without the identity a query asks for is refused."""


def _mentions(annotation: Any, seen: set[int] | None = None) -> bool:
    """Whether a caller identity marker appears anywhere in an annotation.

    Unresolved annotation text (a string or forward reference) counts when it names ``CallerIdentity``. A string that is
    ``Annotated`` metadata is documentation, not a type, and never counts. Nesting has no depth limit: an annotation
    too deep to walk raises, so registration fails closed instead of binding the parameter from the request.
    """
    if isinstance(annotation, CallerIdentity):
        return True
    if isinstance(annotation, str):
        return "CallerIdentity" in annotation
    if isinstance(annotation, typing.ForwardRef):
        return "CallerIdentity" in annotation.__forward_arg__
    seen = set() if seen is None else seen
    if id(annotation) in seen:
        return False
    seen.add(id(annotation))
    value = getattr(annotation, "__value__", None)  # a ``type X = ...`` alias
    if value is not None and _mentions(value, seen):
        return True
    if typing.get_origin(annotation) is typing.Annotated:
        base, *metadata = typing.get_args(annotation)
        return _mentions(base, seen) or any(_mentions(m, seen) for m in metadata if not isinstance(m, str))
    if isinstance(annotation, (list, tuple)):
        return any(_mentions(item, seen) for item in annotation)
    return any(_mentions(item, seen) for item in typing.get_args(annotation))


def caller_identity_of(annotation: Any, query: str, name: str) -> CallerIdentity | None:
    """The caller identity an annotation asks for, or ``None`` when it does not mention one.

    Only ``Annotated[str, CallerIdentity.X]`` (with other metadata, an alias of it, but no ``None``, union or
    container around it) is supported. Any other form that mentions a marker is an error: it would otherwise bind from
    the request.
    """
    if not _mentions(annotation):
        return None
    if typing.get_origin(annotation) is typing.Annotated:
        base, *metadata = typing.get_args(annotation)
        parts = [m for m in metadata if isinstance(m, CallerIdentity)]
        others = [m for m in metadata if m is not parts[0] and not isinstance(m, str)] if parts else []
        if base is str and len(parts) == 1 and not any(_mentions(m) for m in others):
            return parts[0]
    raise TypeError(
        f"Parameter '{name}' of query '{query}' asks for a caller identity, which is only valid on a parameter "
        "annotated exactly 'Annotated[str, CallerIdentity.ID]' or 'Annotated[str, CallerIdentity.USER_NAME]'"
    )


def check_caller_identity_names(descriptor: Any, tenant_query_parameter: str) -> None:
    """Refuse, at registration, a caller identity parameter the host would read from the request as something else."""
    taken = RESERVED_QUERY_KEYS | {tenant_query_parameter.casefold()}
    for parameter in descriptor.caller_identity:
        for name in parameter.request_names:
            if name in taken or name.startswith("wait"):
                raise ValueError(
                    f"Parameter '{parameter.name}' of query '{descriptor.fully_qualified_name}' is a caller identity, "
                    f"and its name '{name}' is a key the host reads from the request: rename it"
                )


def without_caller_identity(arguments: Mapping[str, Any], parameters: list[CallerIdentityParameter]) -> dict[str, Any]:
    """The request arguments without any value for a caller identity parameter, in any capitalisation."""
    if not parameters:
        return dict(arguments)
    names = frozenset().union(*(p.request_names for p in parameters))
    return {k: v for k, v in arguments.items() if str(k).casefold() not in names}


def _present(value: str | None) -> str | None:
    return value if value is not None and value.strip() else None


def resolve_caller_identity(principal: Principal, part: CallerIdentity) -> str | None:
    """The caller's value for ``part``, or ``None`` when the principal is not authenticated or lacks it.

    A blank value counts as missing."""
    if not principal.is_authenticated:
        return None
    if part is CallerIdentity.USER_NAME:
        return _present(principal.claim("preferred_username")) or _present(principal.name)
    return _present(principal.claim("sub"))


def lacks_caller_identity(descriptor: Any, principal: Principal) -> bool:
    """Whether the query asks for a caller identity the principal cannot give."""
    return any(resolve_caller_identity(principal, p.part) is None for p in descriptor.caller_identity)
