# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Name conversions shared by routing, the wire format and proxy generation.

Python names are ``snake_case``; the Arc wire format and generated TypeScript use ``camelCase``;
conventional routes use lowercase ``kebab-case``; namespaces and type names use ``PascalCase``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal

DisplayStyle = Literal["pascal_case", "kebab_case", "as_declared"] | Callable[[str], str]

_KEBAB_1 = re.compile(r"([a-z0-9])([A-Z])")
_KEBAB_2 = re.compile(r"([A-Z]+)([A-Z][a-z])")


def camel(name: str) -> str:
    """Convert ``snake_case`` (or ``PascalCase``) to ``camelCase``.

    >>> camel("first_name")
    'firstName'
    >>> camel("FirstName")
    'firstName'
    """
    parts = [p for p in name.split("_") if p]
    if not parts:
        return ""
    first = parts[0]
    first = first[:1].lower() + first[1:]
    return first + "".join(p[:1].upper() + p[1:] for p in parts[1:])


def pascal(name: str) -> str:
    """Convert ``snake_case`` or ``kebab-case`` to ``PascalCase``.

    >>> pascal("all_authors")
    'AllAuthors'
    >>> pascal("register-author")
    'RegisterAuthor'
    """
    parts = [p for p in re.split(r"[_\-]", name) if p]
    return "".join(p[:1].upper() + p[1:] for p in parts)


def kebab(name: str) -> str:
    """Convert ``PascalCase``, ``camelCase`` or ``snake_case`` to ``kebab-case``.

    >>> kebab("RegisterAuthor")
    'register-author'
    >>> kebab("all_authors")
    'all-authors'
    """
    value = name.replace("_", "-")
    value = _KEBAB_1.sub(r"\1-\2", value)
    value = _KEBAB_2.sub(r"\1-\2", value)
    return value.lower()


def snake(name: str) -> str:
    """Convert ``camelCase`` or ``PascalCase`` to ``snake_case``.

    >>> snake("firstName")
    'first_name'
    """
    return kebab(name).replace("-", "_")


def display(identifier: str, style: DisplayStyle = "pascal_case") -> str:
    """The name to show for a declared id, in the configured style."""
    if callable(style):
        return style(identifier)
    if style == "pascal_case":
        return pascal(identifier)
    if style == "kebab_case":
        return kebab(identifier)
    return identifier


def namespace_segments(module: str, artifact_name: str) -> list[str]:
    """The PascalCase namespace segments of an artifact declared in ``module``.

    The namespace is the module path. When the last module segment is the snake_case form of the artifact
    name (``register_author.py`` holding ``RegisterAuthor``), it is dropped, so a slice folder holding one file
    per artifact and a slice module holding all of them resolve to the same namespace.

    >>> namespace_segments("library.authors.registration.register_author", "RegisterAuthor")
    ['Library', 'Authors', 'Registration']
    >>> namespace_segments("library.authors.registration", "RegisterAuthor")
    ['Library', 'Authors', 'Registration']
    """
    parts = [p for p in module.split(".") if p and p != "__init__"]
    if parts and parts[-1] == snake(artifact_name):
        parts = parts[:-1]
    return [pascal(p) for p in parts]
