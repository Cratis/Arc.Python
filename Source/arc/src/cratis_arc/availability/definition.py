# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The availability vocabulary of an application: audiences, blocks, scopes and context values."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .declaration import gate_of

__all__ = ["Availability", "ContextValue", "ValueProvider"]

ValueProvider = Callable[[dict[str, Any]], Any | Awaitable[Any]]
"""Provides a context value from the ambient values (``tenant``, ``identity``, ``arguments``).

Returns the value, or ``ABSENT`` (or ``None``) when there is none; raising means the value could not be read, which is
never a denial: the caller gets a retryable error.
"""

_EMPTY_GATE: dict[str, Any] = {"kind": "all", "items": []}


@dataclass(frozen=True)
class ContextValue:
    name: str
    provider: ValueProvider
    required: bool = False

    @property
    def origin(self) -> str:
        target = self.provider
        return f"{getattr(target, '__module__', '')}.{getattr(target, '__qualname__', type(target).__qualname__)}"


@dataclass
class Availability:
    """The words an application gates with: audiences, blocks, scopes and context values.

    Example::

        definition = (
            Availability()
            .audience("Plus", "Customers on the Plus package")
            .audience("Admin", "Operators")
            .block("Paid", "Sold with Plus", for_=["Plus", "Admin"])
            .scope("Library.Fleet", with_="Paid")  # everything below the namespace
            .value("vessel", vessel_of)  # read lazily, once per request
        )
    """

    audiences: list[dict[str, str]] = field(default_factory=list)
    blocks: list[dict[str, Any]] = field(default_factory=list)
    scopes: list[dict[str, Any]] = field(default_factory=list)
    values: list[ContextValue] = field(default_factory=list)

    def audience(self, name: str, description: str = "") -> Availability:
        """Declare an audience. A grant for an audience that is not declared never matches."""
        self.audiences.append({"name": name, "description": description})
        return self

    def block(
        self,
        name: str,
        description: str = "",
        *,
        for_: str | Sequence[str] | None = None,
        not_: str | Sequence[str] | None = None,
        with_: str | Sequence[str] | None = None,
        when: Any = None,
    ) -> Availability:
        """Declare a reusable block, used with ``with_=name``. Every word holds."""
        gate = gate_of(for_, not_, with_, when) or dict(_EMPTY_GATE)
        self.blocks.append({"name": name, "description": description, "gate": gate})
        return self

    def scope(
        self,
        namespace: str,
        *,
        for_: str | Sequence[str] | None = None,
        not_: str | Sequence[str] | None = None,
        with_: str | Sequence[str] | None = None,
        when: Any = None,
    ) -> Availability:
        """Gate everything whose namespace is ``namespace`` (``"Library.Fleet"``) or below it."""
        gate = gate_of(for_, not_, with_, when) or dict(_EMPTY_GATE)
        self.scopes.append({"namespace": namespace, "gate": gate})
        return self

    def value(self, name: str, provider: ValueProvider, *, required: bool = False) -> Availability:
        """Declare a context value a ``when`` reads as ``name.path``."""
        if name in ("tenant", "identity", "arguments"):
            raise ValueError(f"'{name}' is reserved: it always comes from the server")
        self.values.append(ContextValue(name, provider, required))
        return self
