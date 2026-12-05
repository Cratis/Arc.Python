# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""What Chronicle adds to the event model: event type ids, reactors, and the reducers and projections of read models."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Any

from cratis_arc.event_model.contributions import (
    EventModelContribution,
    EventTypeContribution,
    ProjectionContribution,
    ReactorContribution,
)
from cratis_chronicle import ProjectionBuilder
from cratis_chronicle.events import event_type_of
from cratis_chronicle.observation import discover_handlers
from cratis_chronicle.projections import projection_descriptor_of
from cratis_chronicle.reactors import reactor_descriptor_of
from cratis_chronicle.reducers import reducer_descriptor_of

if TYPE_CHECKING:
    from cratis_arc import Arc
    from cratis_chronicle import Artifacts

__all__ = ["event_model_contribution", "projection_events"]

logger = logging.getLogger("cratis_arc_chronicle")


def _unique(classes: Iterable[type]) -> tuple[type, ...]:
    return tuple(dict.fromkeys(classes))


def projection_events(projection: type, read_model: type) -> tuple[type, ...]:
    """The event types a projection maps, joins or removes with, read by running its ``define`` method."""
    builder = ProjectionBuilder(read_model)
    projection().define(builder)

    def walk(definition: Any) -> Iterable[type]:
        # The builder keeps its declarations privately; the client has no public way to list them.
        yield from (b.event_class for b in getattr(definition, "_from", ()))
        yield from (b.event_class for b in getattr(definition, "_join", ()))
        yield from (r.event_class for r in getattr(definition, "_removed_with", ()))
        for child in getattr(definition, "_children", {}).values():
            yield from walk(child)

    return _unique(walk(builder))


def _handled(cls: type, read_model: type | None = None) -> tuple[type, ...]:
    return _unique(h.event_class for h in discover_handlers(cls, read_model=read_model).values())


def event_model_contribution(artifacts: Artifacts) -> EventModelContribution:
    """The event model contribution of a set of Chronicle artifacts."""
    event_types = [EventTypeContribution(cls, id=event_type_of(cls).id) for cls in artifacts.event_types]
    reactors = []
    for cls in artifacts.reactors:
        descriptor = reactor_descriptor_of(cls)
        reactors.append(ReactorContribution(cls, handles=_handled(cls), id=descriptor.id if descriptor else None))
    projections: list[ProjectionContribution] = []
    for cls in artifacts.reducers:
        reducer = reducer_descriptor_of(cls)
        if reducer is not None:
            projections.append(
                ProjectionContribution(
                    cls, read_model=reducer.read_model, consumes=_handled(cls, reducer.read_model), kind="reducer"
                )
            )
    for cls in artifacts.projections:
        projection = projection_descriptor_of(cls)
        if projection is None:
            continue
        try:
            consumes = projection_events(cls, projection.read_model)
        except Exception as error:  # noqa: BLE001 - a projection that cannot be defined here is shown without events
            logger.warning("Could not read the events of projection '%s': %s", cls.__qualname__, error)
            consumes = ()
        projections.append(ProjectionContribution(cls, read_model=projection.read_model, consumes=consumes))
    return EventModelContribution(event_types=event_types, reactors=reactors, projections=projections)


def contributor(packages: Sequence[str] | None) -> Callable[[Arc], EventModelContribution]:
    """The event model contributor of the extension: the artifacts of ``packages`` (the application's by default)."""
    from .extension import artifacts_of

    def contribute(arc: Arc) -> EventModelContribution:
        arc.build()
        return event_model_contribution(artifacts_of(packages if packages is not None else arc.packages))

    return contribute
