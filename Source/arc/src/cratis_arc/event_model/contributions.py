# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""What integrations add to the event model.

Arc knows commands, read models and queries. An event store integration (Chronicle) knows the rest: the ids of
event types, reactors and the events they handle and emit, and the projections and reducers that build read models.
It contributes them through a callable registered on the application::

    def contribute(arc: Arc) -> EventModelContribution:
        return EventModelContribution(
            event_types=[EventTypeContribution(AuthorRegistered, id="author-registered")],
            reactors=[ReactorContribution(NotifyAuthor, handles=(AuthorRegistered,), emits=(AuthorNotified,))],
            projections=[ProjectionContribution(AuthorProjection, read_model=Author, consumes=(AuthorRegistered,))],
        )

    add_contributor(arc, contribute)

The callables are kept in ``arc.features["event_model.contributors"]`` and called each time the model is built.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from ..application import Arc

__all__ = [
    "CONTRIBUTORS",
    "Contributor",
    "EventModelContribution",
    "EventTypeContribution",
    "ProjectionContribution",
    "ReactorContribution",
    "add_contributor",
    "contributions_of",
]

CONTRIBUTORS = "event_model.contributors"


@dataclass(frozen=True)
class EventTypeContribution:
    """An event type and the id it is stored under.

    Args:
        type: The event class.
        id: The declared event type id (kebab-case ids are shown in the configured display style).
        tags: Tags of the event type.
        schema: The JSON schema of the event; derived from the class when left out.
    """

    type: Any
    id: str
    tags: tuple[str, ...] = ()
    schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class ReactorContribution:
    """A reactor: what it reacts to and the events it records.

    A reactor in the same slice as a command is drawn as an automation that runs that command.

    Args:
        type: The reactor class; its module places it in a slice.
        handles: The event types it reacts to, in the order it declares them.
        emits: The event types it appends itself.
        id: The declared reactor id, for its display name.
        namespace: A dotted namespace instead of the one derived from the module.
        doc: A description; defaults to the first paragraph of the class docstring.
    """

    type: Any
    handles: tuple[Any, ...] = ()
    emits: tuple[Any, ...] = ()
    id: str | None = None
    namespace: str | None = None
    doc: str | None = None


@dataclass(frozen=True)
class ProjectionContribution:
    """A projection or reducer that builds a read model from events.

    Args:
        type: The projection or reducer class; its module places it in a slice.
        read_model: The read model type it builds.
        consumes: The event types it consumes.
        kind: ``"projection"`` or ``"reducer"``.
        namespace: A dotted namespace instead of the one derived from the module.
    """

    type: Any
    read_model: Any
    consumes: tuple[Any, ...] = ()
    kind: Literal["projection", "reducer"] = "projection"
    namespace: str | None = None


@dataclass(frozen=True)
class EventModelContribution:
    """Everything one integration adds to the event model.

    Args:
        event_types: Event types with their ids.
        reactors: Reactors with the events they handle and emit.
        projections: Projections and reducers with the events they consume.
        appends: Events a command appends that its ``handle`` annotation does not name, by command type.
    """

    event_types: Sequence[EventTypeContribution] = ()
    reactors: Sequence[ReactorContribution] = ()
    projections: Sequence[ProjectionContribution] = ()
    appends: Mapping[type, Sequence[Any]] = field(default_factory=dict)


Contributor = Callable[["Arc"], EventModelContribution | None]


def add_contributor(arc: Arc, contributor: Contributor) -> None:
    """Register ``contributor`` with ``arc``; it is called each time the event model is built."""
    contributors: list[Contributor] = arc.features.setdefault(CONTRIBUTORS, [])
    if contributor not in contributors:
        contributors.append(contributor)


def contributions_of(arc: Arc) -> EventModelContribution:
    """Every contribution registered with ``arc``, merged into one."""
    event_types: list[EventTypeContribution] = []
    reactors: list[ReactorContribution] = []
    projections: list[ProjectionContribution] = []
    appends: dict[type, list[Any]] = {}
    for contributor in arc.features.get(CONTRIBUTORS, []):
        contribution = contributor(arc)
        if contribution is None:
            continue
        event_types.extend(contribution.event_types)
        reactors.extend(contribution.reactors)
        projections.extend(contribution.projections)
        for command, events in contribution.appends.items():
            appends.setdefault(command, []).extend(events)
    return EventModelContribution(event_types=event_types, reactors=reactors, projections=projections, appends=appends)
