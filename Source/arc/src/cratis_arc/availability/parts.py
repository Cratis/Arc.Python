# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""``/.cratis/availability``: the observable query listing what is not available to the caller.

It is a real Arc query (the read model ``Cratis.Arc.Availability.AvailableParts`` with the observable query
``ObserveUnavailable`` on the explicit route ``/.cratis/availability``), the same as Arc on .NET, so it is served over
HTTP snapshots, direct SSE and WebSockets and through the hubs like any other observable query. It answers::

    {"unavailable": [{"name": "Library.Fleet.Vessels.Dock.DockVessel", "module": "Fleet", "feature": "Vessels",
                      "slice": "Dock", "reason": "NotAvailable"}]}

and again whenever audiences, suspensions or overrides change. ``?part=<name>&arguments=<json>`` asks about one part.
A decision that cannot be made is a retryable error (503), never a list; ``arguments`` that are not a JSON object are a
validation error (400). Both are produced by a query filter of the extension, before the query runs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from ..artifacts import AuthorizationOptions, QueryFunction, QueryOptions, ReadModelOptions
from ..context import ArcContext
from ..observable import Observable

if TYPE_CHECKING:
    from .extension import AvailabilityExtension

__all__ = ["ROUTE", "AvailableParts", "UnavailablePart", "observe_unavailable"]

ROUTE = "/.cratis/availability"
DECISION_ITEM = "cratis.arc.availability.unavailable"


class UnavailablePart(BaseModel):
    """A part that is not available, and why: ``NotAvailable`` or ``Suspended``."""

    name: str
    module: str = ""
    feature: str = ""
    slice: str = ""
    reason: str = "NotAvailable"


class AvailableParts(BaseModel):
    """What is not available to the caller. Everything not listed is available."""

    unavailable: list[UnavailablePart] = Field(default_factory=list)


async def _observe_unavailable(
    context: ArcContext, part: str | None = None, arguments: str | None = None
) -> Observable[AvailableParts]:
    """Observes the parts that are not available to the current context."""
    # `part` and `arguments` are read, checked and decided by the extension's query filter before this runs.
    del part, arguments
    extension: AvailabilityExtension = context.arc.features["availability"]
    return extension.observe(context, context.items.get(DECISION_ITEM))


_observe_unavailable.__name__ = "observe_unavailable"

AvailableParts.__arc_read_model__ = ReadModelOptions(  # type: ignore[attr-defined]
    namespace="Cratis.Arc.Availability", authorization=AuthorizationOptions(allow_anonymous=True)
)
AvailableParts.__arc_built_in__ = True  # type: ignore[attr-defined]

observe_unavailable = QueryFunction(
    _observe_unavailable,
    QueryOptions(route=ROUTE, observable=True, authorization=AuthorizationOptions(allow_anonymous=True)),
)
observe_unavailable.owner = AvailableParts
