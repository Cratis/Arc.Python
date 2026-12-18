# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Query parameters filled from the identity of the caller, never from the request."""

from __future__ import annotations

import enum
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
        """The lowercase names a request could send the parameter under."""
        return frozenset({self.name.lower(), camel(self.name).lower()})


def caller_identity_of(annotation: Any, query: str, name: str) -> CallerIdentity | None:
    """The caller identity an annotation asks for, or ``None``. Anything but a ``str`` marked so is an error."""
    import typing

    if typing.get_origin(annotation) is not typing.Annotated:
        return None
    base, *metadata = typing.get_args(annotation)
    parts = [m for m in metadata if isinstance(m, CallerIdentity)]
    if not parts:
        return None
    if base is not str or len(parts) > 1:
        raise TypeError(
            f"Parameter '{name}' of query '{query}' is marked with a caller identity, "
            "which is only valid on a parameter annotated 'str'"
        )
    return parts[0]


def without_caller_identity(arguments: Mapping[str, Any], parameters: list[CallerIdentityParameter]) -> dict[str, Any]:
    """The request arguments without any value for a caller identity parameter, in any capitalisation."""
    if not parameters:
        return dict(arguments)
    names = frozenset().union(*(p.request_names for p in parameters))
    return {k: v for k, v in arguments.items() if str(k).lower() not in names}


def resolve_caller_identity(principal: Principal, part: CallerIdentity) -> str | None:
    """The caller's value for ``part``, or ``None`` when the principal is not authenticated or lacks it."""
    if not principal.is_authenticated:
        return None
    value = principal.claim("sub")
    if part is CallerIdentity.USER_NAME:
        value = principal.claim("preferred_username") or principal.name
    return value or None
