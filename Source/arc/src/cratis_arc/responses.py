# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Response value handlers: what happens to the values a command handler returns.

A value a handler claims (an event, for the Chronicle integration) is handled; any other value is the command's
response. Integrations register a handler on the application and a type predicate here, so descriptors and proxies
know a returned event is not part of the response.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .context import ArcContext
    from .descriptors import CommandDescriptor
    from .results import CommandResult

__all__ = [
    "CommandContext",
    "ResponseValueHandler",
    "is_handled_type",
    "register_handled_type",
]

_PREDICATES: list[Callable[[Any], bool]] = []


def register_handled_type(predicate: Callable[[Any], bool]) -> None:
    """Register a predicate for types whose instances a response value handler consumes (such as event types)."""
    if predicate not in _PREDICATES:
        _PREDICATES.append(predicate)


def is_handled_type(annotation: Any) -> bool:
    if annotation is None:
        return False
    return any(_safe(p, annotation) for p in _PREDICATES)


def _safe(predicate: Callable[[Any], bool], annotation: Any) -> bool:
    try:
        return bool(predicate(annotation))
    except Exception:  # noqa: BLE001
        return False


@dataclass
class CommandContext:
    """The command being executed, with what its handler returned so far."""

    command: Any
    descriptor: CommandDescriptor
    context: ArcContext
    values: list[Any] = field(default_factory=list)
    response: Any = None
    items: dict[Any, Any] = field(default_factory=dict)


class ResponseValueHandler(Protocol):
    """Consumes values a command handler returns, such as events to append."""

    def can_handle(self, context: CommandContext, value: Any) -> bool: ...

    async def handle(self, context: CommandContext, values: list[Any]) -> CommandResult | None:
        """Handle every value this handler claimed, at once. Return a result to report failures."""
        ...
