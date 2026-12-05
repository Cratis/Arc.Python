# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""How document members and collections are named.

A naming policy turns a Python field name into the name of a stored member, and a document type into the name of
its collection. Configure it once, before writing data: changing it does not rename what is already stored.

* ``"camel_case"`` (default): ``display_name`` is stored as ``displayName`` and ``Author`` lives in ``author``,
  matching the Arc wire format and the read models Chronicle projects.
* ``"snake_case"``: ``display_name`` and ``author``.
* ``"as_declared"``: ``display_name`` and ``Author``.

The id field (``id`` unless :func:`~cratis_arc_mongodb.document` says otherwise) is always stored as ``_id``.
"""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from cratis_arc.naming import camel, snake

__all__ = [
    "AsDeclaredNamingPolicy",
    "CamelCaseNamingPolicy",
    "NamingPolicy",
    "NamingPolicyName",
    "SnakeCaseNamingPolicy",
    "naming_policy",
]

NamingPolicyName = Literal["camel_case", "snake_case", "as_declared"]


@runtime_checkable
class NamingPolicy(Protocol):
    """Names stored members and collections."""

    def property_name(self, name: str) -> str:
        """The stored member name of a Python field."""
        ...

    def collection_name(self, document_type: type) -> str:
        """The collection name of a document type."""
        ...


class CamelCaseNamingPolicy:
    """``camelCase`` members and collections: ``displayName`` in ``author``."""

    def property_name(self, name: str) -> str:
        return camel(name)

    def collection_name(self, document_type: type) -> str:
        name = document_type.__name__
        return name[:1].lower() + name[1:]


class SnakeCaseNamingPolicy:
    """``snake_case`` members and collections: ``display_name`` in ``read_model``."""

    def property_name(self, name: str) -> str:
        return snake(name)

    def collection_name(self, document_type: type) -> str:
        return snake(document_type.__name__)


class AsDeclaredNamingPolicy:
    """Names exactly as declared: ``display_name`` in ``Author``."""

    def property_name(self, name: str) -> str:
        return name

    def collection_name(self, document_type: type) -> str:
        return document_type.__name__


_BUILT_IN: dict[str, NamingPolicy] = {
    "camel_case": CamelCaseNamingPolicy(),
    "snake_case": SnakeCaseNamingPolicy(),
    "as_declared": AsDeclaredNamingPolicy(),
}


def naming_policy(policy: NamingPolicyName | NamingPolicy | None) -> NamingPolicy:
    """The naming policy for a built-in name or a custom policy; ``None`` is ``camel_case``."""
    if policy is None:
        return _BUILT_IN["camel_case"]
    if isinstance(policy, str):
        try:
            return _BUILT_IN[policy]
        except KeyError:
            raise ValueError(
                f"Unknown naming policy '{policy}'; use one of {', '.join(sorted(_BUILT_IN))} or a NamingPolicy"
            ) from None
    return policy
