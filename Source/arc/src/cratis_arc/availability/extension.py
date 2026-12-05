# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Availability as an Arc extension: the gate, ``/.cratis/availability`` and the development tools."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..context import ArcContext
from ..descriptors import CommandDescriptor, QueryDescriptor
from ..observable import ObservableSubject
from ..pipeline import GateOutcome
from ..results import QueryResult, ValidationResult
from .declaration import named_conditions
from .definition import Availability
from .development import AvailabilityOverrides
from .engine import UNDECIDED, AvailabilityFailure, Decision, DecisionKind, Environment, Part, decide
from .parts import DECISION_ITEM, AvailableParts, UnavailablePart, observe_unavailable
from .sources import AudienceSource, AudienceSubject, SuspensionSource

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response

    from ..application import Arc
    from ..hosting.asgi import ArcHost

__all__ = ["MODEL_ROUTE", "OVERRIDES_ROUTE", "AvailabilityExtension"]

logger = logging.getLogger("cratis_arc.availability")

MODEL_ROUTE = "/.cratis/availability/model"
OVERRIDES_ROUTE = "/.cratis/availability/overrides"
RETRY_MESSAGE = "The availability could not be decided. Try again."


async def _await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def _value_reader(provider: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
    async def read(ambient: dict[str, Any]) -> Any:
        return await _await(provider(ambient))

    return read


@dataclass
class _Observer:
    subject: ObservableSubject[AvailableParts]
    context: ArcContext
    part: str | None
    arguments: dict[str, Any]
    loop: asyncio.AbstractEventLoop


class AvailabilityExtension:
    """Gates commands and queries by audience and suspension::

        memory = InMemoryAvailability()
        arc.use(AvailabilityExtension(definition=definition, audience_source=memory, suspension_source=memory))

    Args:
        definition: The :class:`Availability` vocabulary. Defaults to an empty one.
        audience_source: Who holds which audience. Without one, nobody holds any.
        suspension_source: The suspended paths. Without one, nothing is suspended.
        development_tools: Serve ``/.cratis/availability/model`` and ``/.cratis/availability/overrides`` and apply
            the overrides. ``None`` (default) does so in Development only.
    """

    def __init__(
        self,
        *,
        definition: Availability | None = None,
        audience_source: AudienceSource | None = None,
        suspension_source: SuspensionSource | None = None,
        development_tools: bool | None = None,
    ) -> None:
        self.definition = definition or Availability()
        self.audience_source = audience_source
        self.suspension_source = suspension_source
        self.development_tools = development_tools
        self.overrides = AvailabilityOverrides()
        self.arc: Arc | None = None
        self._parts: dict[tuple[str, Any], Part] | None = None
        self._observers: list[_Observer] = []

    # -- configuration ------------------------------------------------------------------------------------------

    def configure(self, arc: Arc) -> None:
        from ..hosting.routes import HttpRoute

        self.arc = arc
        arc.features["availability"] = self
        arc.add_availability_gate(self.gate)
        arc.add_query_filter(self._parts_filter)
        arc.add_read_model(AvailableParts, observe_unavailable)
        arc.add_route(HttpRoute(MODEL_ROUTE, ("GET",), self._model_route))
        arc.add_route(HttpRoute(OVERRIDES_ROUTE, ("POST",), self._overrides_route))
        for source in {id(s): s for s in (self.audience_source, self.suspension_source) if s is not None}.values():
            add_listener = getattr(source, "add_listener", None)
            if callable(add_listener):
                add_listener(self.changed)

    @property
    def development_active(self) -> bool:
        """Whether the development tools are served and the overrides applied."""
        if self.development_tools is None:
            return self.arc is not None and self.arc.options.is_development
        return self.development_tools

    # -- parts --------------------------------------------------------------------------------------------------

    @property
    def parts(self) -> list[Part]:
        """Every command and query of the application as an availability part, sorted by name."""
        return sorted(self._part_map().values(), key=lambda p: p.name)

    def _part_map(self) -> dict[tuple[str, Any], Part]:
        if self._parts is None:
            assert self.arc is not None, "The extension is not configured"
            arc = self.arc.build()
            skip = arc.options.segments_to_skip
            parts: dict[tuple[str, Any], Part] = {}
            for command in arc.commands:
                parts[("command", command.type)] = self._part(
                    command.full_name, "command", command.namespace, command.location(skip), [command.availability]
                )
            for query in arc.queries:
                read_model = query.read_model
                if read_model is not None and getattr(read_model.type, "__arc_built_in__", False):
                    continue
                own = [read_model.availability if read_model else None, query.availability]
                parts[("query", query.function)] = self._part(
                    query.fully_qualified_name,
                    "readModel",
                    query.namespace,
                    query.location(skip),
                    own,
                    owner=query.container,
                )
            self._parts = parts
        return self._parts

    def _part(
        self, name: str, kind: str, namespace: list[str], location: Any, own: list[Any], owner: str | None = None
    ) -> Part:
        full = ".".join(namespace)
        scopes = sorted(
            (s for s in self.definition.scopes if full == s["namespace"] or full.startswith(s["namespace"] + ".")),
            key=lambda s: (len(s["namespace"]), s["namespace"]),
        )
        gates = tuple([s["gate"] for s in scopes] + [g for g in own if g])
        return Part(name, kind, location.module, location.feature, location.slice, gates, owner)

    def part_for(self, descriptor: CommandDescriptor | QueryDescriptor) -> Part | None:
        """The part of a command or query descriptor, or ``None`` for one availability does not cover."""
        if isinstance(descriptor, CommandDescriptor):
            return self._part_map().get(("command", descriptor.type))
        return self._part_map().get(("query", descriptor.function))

    # -- deciding -----------------------------------------------------------------------------------------------

    async def decide(self, context: ArcContext, part: Part, arguments: dict[str, Any] | None = None) -> Decision:
        """Decide a part for a context. Raises :class:`AvailabilityFailure` when it cannot be decided."""
        overrides = self.overrides if self.development_active else AvailabilityOverrides()
        switch = overrides.switch(part)
        if switch == "off":
            return Decision(DecisionKind.UNAVAILABLE, ("switched off",))
        if switch == "on":
            return Decision(DecisionKind.AVAILABLE)
        if not part.gates and self.suspension_source is None:
            return Decision(DecisionKind.AVAILABLE)
        try:
            return await decide(part, await self._environment(context, arguments or {}, overrides))
        except AvailabilityFailure:
            raise
        except Exception as error:  # noqa: BLE001
            raise AvailabilityFailure(str(error)) from error

    async def _environment(
        self, context: ArcContext, arguments: dict[str, Any], overrides: AvailabilityOverrides
    ) -> Environment:
        suspended: list[str] = []
        if self.suspension_source is not None:
            suspended = list(await _await(self.suspension_source.suspended()))
        declared = {a["name"] for a in self.definition.audiences}
        tenant = context.tenant_id
        user = context.principal.id

        async def audiences() -> Any:
            if self.audience_source is None:
                held: list[str] = []
            else:
                subject = AudienceSubject(tenant=tenant, user=user, application=self.arc)
                names = await _await(self.audience_source.grants(subject))
                if names is UNDECIDED or names is None:
                    return UNDECIDED
                held = list(names)
            return [name for name in overrides.audiences(held) if name in declared]

        return Environment(
            # The tenant and the identity come from the server; nothing in the arguments replaces them.
            ambient={
                "tenant": tenant,
                "identity": {"user": user, "isSystem": False},
                "arguments": dict(arguments),
            },
            audiences=audiences,
            values={v.name: _value_reader(v.provider) for v in self.definition.values},
            blocks={b["name"]: b["gate"] for b in self.definition.blocks},
            conditions=named_conditions(),
            suspended=suspended,
        )

    async def gate(
        self, context: ArcContext, descriptor: CommandDescriptor | QueryDescriptor, arguments: dict[str, Any]
    ) -> GateOutcome | None:
        """The availability gate the pipelines run first."""
        part = self.part_for(descriptor)
        if part is None:
            return None
        try:
            decision = await self.decide(context, part, arguments)
        except AvailabilityFailure as error:
            logger.warning("Availability of %s could not be decided: %s", part.name, error)
            return GateOutcome(retryable=True, message=RETRY_MESSAGE)
        if decision.is_available:
            return None
        logger.debug("%s is not available (%s)", part.name, "; ".join(decision.causes) or decision.kind.value)
        return GateOutcome(reason=decision.reason or "NotAvailable")

    async def unavailable(
        self, context: ArcContext, part: str | None = None, arguments: dict[str, Any] | None = None
    ) -> list[UnavailablePart]:
        """What is not available to the caller; with ``part``, only that part. Raises :class:`AvailabilityFailure`."""
        result = []
        for candidate in self.parts:
            if part and candidate.name != part:
                continue
            decision = await self.decide(context, candidate, arguments)
            if not decision.is_available:
                result.append(
                    UnavailablePart(
                        name=candidate.name,
                        module=candidate.module,
                        feature=candidate.feature,
                        slice=candidate.slice,
                        reason=decision.reason or "NotAvailable",
                    )
                )
        return result

    # -- /.cratis/availability ----------------------------------------------------------------------------------

    async def _parts_filter(self, context: ArcContext, descriptor: QueryDescriptor) -> QueryResult | None:
        if descriptor.function is not observe_unavailable.function:
            return None
        raw = {str(k).lower(): v for k, v in (context.query.arguments if context.query else {}).items()}
        part = raw.get("part") or None
        arguments: Any = raw.get("arguments") or {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = None
        if not isinstance(arguments, dict):
            result = QueryResult(correlation_id=context.correlation_id)
            result.validation_results.append(
                ValidationResult.error("The arguments are not a JSON object.", ["arguments"], reason="malformedRequest")
            )
            return result
        try:
            unavailable = await self.unavailable(context, part, arguments)
        except AvailabilityFailure as error:
            logger.warning("Availability could not be decided: %s", error)
            result = QueryResult(correlation_id=context.correlation_id, is_retryable=True)
            result.exception_messages.append(RETRY_MESSAGE)
            return result
        context.items[DECISION_ITEM] = {"part": part, "arguments": arguments, "unavailable": unavailable}
        return None

    def observe(self, context: ArcContext, decided: dict[str, Any] | None) -> ObservableSubject[AvailableParts]:
        """A stream of what is not available to ``context``, emitting again each time :meth:`changed` is called."""
        decided = decided or {"part": None, "arguments": {}, "unavailable": []}
        subject: ObservableSubject[AvailableParts] = ObservableSubject(
            AvailableParts(unavailable=decided["unavailable"])
        )
        observer = _Observer(subject, context, decided["part"], decided["arguments"], asyncio.get_running_loop())
        self._observers.append(observer)

        def remove() -> None:
            if observer in self._observers:
                self._observers.remove(observer)

        subject.on_close(remove)
        return subject

    def changed(self) -> None:
        """Audiences, suspensions or overrides changed: open ``/.cratis/availability`` sessions decide again.

        Safe to call from any thread.
        """
        for observer in list(self._observers):
            if observer.loop.is_closed():
                continue
            observer.loop.call_soon_threadsafe(self._schedule_refresh, observer)

    def _schedule_refresh(self, observer: _Observer) -> None:
        observer.loop.create_task(self._refresh(observer))

    async def _refresh(self, observer: _Observer) -> None:
        try:
            unavailable = await self.unavailable(observer.context, observer.part, observer.arguments)
        except AvailabilityFailure as error:
            logger.warning("Availability could not be decided again: %s", error)
            return
        value = AvailableParts(unavailable=unavailable)
        if value != observer.subject.value:
            observer.subject.next(value)

    # -- development tools --------------------------------------------------------------------------------------

    def apply_overrides(self, overrides: AvailabilityOverrides | dict[str, Any]) -> AvailabilityOverrides:
        """Replace the overrides and tell open sessions. Raises when the development tools are not active."""
        if not self.development_active:
            raise RuntimeError("Availability overrides are only applied when the development tools are active")
        self.overrides = (
            overrides if isinstance(overrides, AvailabilityOverrides) else AvailabilityOverrides.from_wire(overrides)
        )
        self.changed()
        return self.overrides

    def model(self) -> dict[str, Any]:
        """What ``GET /.cratis/availability/model`` answers."""
        return {
            "overrides": self.overrides.to_wire(),
            "audiences": [
                {"name": a["name"], "description": a["description"], "source": ""}
                for a in sorted(self.definition.audiences, key=lambda a: a["name"])
            ],
            "blocks": [
                {"name": b["name"], "description": b["description"], "source": "", "alternatives": []}
                for b in self.definition.blocks
            ],
            "gates": [],
            "contextValues": [
                {"name": v.name, "type": "", "origin": v.origin, "required": v.required} for v in self.definition.values
            ],
            "personas": [],
        }

    async def _development_context(self, request: Request, host: ArcHost) -> ArcContext | Response | None:
        if not self.development_active or host.arc.options.introspection_mode is False:
            return None
        context = await host.context_or_401(request)
        if not isinstance(context, ArcContext):
            return context
        return host.discovery_allowed(context) or context

    async def _model_route(self, request: Request, host: ArcHost) -> Response | None:
        context = await self._development_context(request, host)
        if not isinstance(context, ArcContext):
            return context
        return host.json(context, request, 200, self.model())

    async def _overrides_route(self, request: Request, host: ArcHost) -> Response | None:
        from starlette.responses import Response

        context = await self._development_context(request, host)
        if not isinstance(context, ArcContext):
            return context
        ok, body = await host.read_json(request)
        if not ok or not isinstance(body, dict):
            return Response(status_code=400)
        applied = self.apply_overrides(body)
        return host.json(context, request, 200, applied.to_wire())
