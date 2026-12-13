# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Availability as an Arc extension: the gate, ``/.cratis/availability`` and ``/.cratis/availability/model``.

What a request sees is layered: the gates and the grants the caller really holds, then the preset of the rehearsal the
request runs in (the audiences it grants, the parts it suspends), then the caller's own availability overrides, as
far as its override permission goes. Suspensions are never overridable.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..context import ArcContext
from ..descriptors import CommandDescriptor, QueryDescriptor
from ..observable import ObservableSubject
from ..pipeline import GateOutcome
from ..rehearsals.model import Rehearsal
from ..rehearsals.resolution import rehearsal_of
from ..results import QueryResult, ValidationResult
from ..structure import location_segments
from .declaration import named_conditions
from .definition import Availability
from .engine import UNDECIDED, AvailabilityFailure, Decision, DecisionKind, Environment, Part, decide, suspended_by
from .overrides import AvailabilityOverrides, OverrideDecodeError, OverrideManifest, decode_overrides
from .parts import DECISION_ITEM, AvailableParts, UnavailablePart, observe_unavailable
from .sources import AudienceSource, AudienceSubject, SuspensionSource

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response

    from ..application import Arc
    from ..hosting.asgi import ArcHost

__all__ = ["MODEL_ROUTE", "AvailabilityExtension", "AvailabilityLayers"]

logger = logging.getLogger("cratis_arc.availability")

MODEL_ROUTE = "/.cratis/availability/model"
SWITCHED_OFF = "Switched off by an availability override"
LAYERS_ITEM = "cratis_arc.availability.layers"
RETRY_MESSAGE = "The availability could not be decided. Try again."


async def _await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def _value_reader(provider: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
    async def read(ambient: dict[str, Any]) -> Any:
        return await _await(provider(ambient))

    return read


@dataclass(frozen=True)
class AvailabilityLayers:
    """What the rehearsal preset and the caller's overrides layer on top of production for one request.

    Args:
        rehearsal: The rehearsal the request runs in, or ``None`` for production.
        grants: The declared audiences the rehearsal grants.
        suspends: The paths the rehearsal suspends.
        overrides: The caller's overrides, as far as its permission goes.
    """

    rehearsal: Rehearsal | None = None
    grants: tuple[str, ...] = ()
    suspends: tuple[str, ...] = ()
    overrides: AvailabilityOverrides = AvailabilityOverrides()

    @property
    def is_empty(self) -> bool:
        return self.rehearsal is None and self.overrides.is_empty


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
    """

    def __init__(
        self,
        *,
        definition: Availability | None = None,
        audience_source: AudienceSource | None = None,
        suspension_source: SuspensionSource | None = None,
    ) -> None:
        self.definition = definition or Availability()
        self.audience_source = audience_source
        self.suspension_source = suspension_source
        self.arc: Arc | None = None
        self._parts: dict[tuple[str, Any], Part] | None = None
        self._override_manifest: OverrideManifest | None = None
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
        for source in {id(s): s for s in (self.audience_source, self.suspension_source) if s is not None}.values():
            add_listener = getattr(source, "add_listener", None)
            if callable(add_listener):
                add_listener(self.changed)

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

    @property
    def override_manifest(self) -> OverrideManifest:
        """The entries overrides are encoded against: the declared audiences, then every module, feature and slice
        path of the application."""
        if self._override_manifest is None:
            paths: set[str] = set()
            for part in self._part_map().values():
                segments = location_segments(part.module, part.feature, part.slice)
                paths.update("/".join(segments[:length]) for length in range(1, len(segments) + 1))
            self._override_manifest = OverrideManifest.of((a["name"] for a in self.definition.audiences), paths)
        return self._override_manifest

    def layers(self, context: ArcContext) -> AvailabilityLayers:
        """What the rehearsal preset and the caller's overrides layer on top of production for ``context``.

        Overrides that cannot be decoded, or are encoded against another manifest version, are dropped and logged.
        """
        rehearsal = rehearsal_of(context)
        cached = context.items.get(LAYERS_ITEM)
        if cached is not None and cached[0] is rehearsal:
            return cached[1]  # type: ignore[no-any-return]
        overrides = AvailabilityOverrides()
        if rehearsal.availability_overrides is not None:
            try:
                decoded = decode_overrides(rehearsal.availability_overrides, self.override_manifest)
                overrides = decoded.permitted_by(rehearsal.override_permission)
            except OverrideDecodeError as error:
                logger.info("The availability overrides of a request could not be applied and were dropped: %s", error)
        declared = {a["name"] for a in self.definition.audiences}
        preset = rehearsal.rehearsal
        layers = AvailabilityLayers(
            rehearsal=preset,
            grants=tuple(g for g in preset.grants if g in declared) if preset else (),
            suspends=preset.suspends if preset else (),
            overrides=overrides,
        )
        context.items[LAYERS_ITEM] = (rehearsal, layers)
        return layers

    async def decide(self, context: ArcContext, part: Part, arguments: dict[str, Any] | None = None) -> Decision:
        """Decide a part for a context. Raises :class:`AvailabilityFailure` when it cannot be decided.

        A suspension is decided first, before any override and any gate: neither a real suspension nor one of the
        rehearsal preset can be overridden. The caller's overrides come next, whatever the gates say, then the gates.
        """
        layers = self.layers(context)
        if not part.gates and self.suspension_source is None and layers.is_empty:
            return Decision(DecisionKind.AVAILABLE)
        try:
            suspended = await self._suspended(layers)
            if suspended_by(part, suspended):
                return Decision(DecisionKind.SUSPENDED)
            switch = layers.overrides.switch(part)
            if switch == "off":
                return Decision(DecisionKind.UNAVAILABLE, (SWITCHED_OFF,))
            if switch == "on" or not part.gates:
                return Decision(DecisionKind.AVAILABLE)
            return await decide(part, self._environment(context, arguments or {}, layers))
        except AvailabilityFailure:
            raise
        except Exception as error:  # noqa: BLE001
            raise AvailabilityFailure(str(error)) from error

    async def _suspended(self, layers: AvailabilityLayers) -> list[str]:
        suspended = list(layers.suspends)
        if self.suspension_source is not None:
            suspended.extend(await _await(self.suspension_source.suspended()))
            suspended_in = getattr(self.suspension_source, "suspended_in", None)
            if layers.rehearsal is not None and callable(suspended_in):
                suspended.extend(await _await(suspended_in(layers.rehearsal.name)))
        return suspended

    def _environment(self, context: ArcContext, arguments: dict[str, Any], layers: AvailabilityLayers) -> Environment:
        declared = {a["name"] for a in self.definition.audiences}
        tenant = context.tenant_id
        user = context.principal.id
        rehearsal = layers.rehearsal.name if layers.rehearsal is not None else None

        async def audiences() -> Any:
            if self.audience_source is None:
                held: list[str] = []
            else:
                subject = AudienceSubject(tenant=tenant, user=user, application=self.arc, rehearsal=rehearsal)
                names = await _await(self.audience_source.grants(subject))
                if names is UNDECIDED or names is None:
                    return UNDECIDED
                held = list(names)
            return [name for name in layers.overrides.audiences([*held, *layers.grants]) if name in declared]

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
        )

    async def is_available_to(self, context: ArcContext, gates: Sequence[dict[str, Any]]) -> bool:
        """Whether every gate holds for the caller of ``context`` as in production, such as the gates of who may select
        a rehearsal.

        The caller's audiences are its tenant, user and system grants, without a rehearsal: neither a rehearsal's
        preset nor rehearsal-level grants count, and the caller's availability overrides do not apply. A gate that
        cannot be decided does not hold.
        """
        if not gates:
            return False
        declared = {a["name"] for a in self.definition.audiences}
        tenant = context.tenant_id
        user = context.principal.id

        async def audiences() -> Any:
            if self.audience_source is None:
                return []
            subject = AudienceSubject(tenant=tenant, user=user, application=self.arc, rehearsal=None)
            names = await _await(self.audience_source.grants(subject))
            if names is UNDECIDED or names is None:
                return UNDECIDED
            return [name for name in names if name in declared]

        environment = Environment(
            ambient={"tenant": tenant, "identity": {"user": user, "isSystem": False}},
            audiences=audiences,
            values={v.name: _value_reader(v.provider) for v in self.definition.values},
            blocks={b["name"]: b["gate"] for b in self.definition.blocks},
            conditions=named_conditions(),
        )
        try:
            decision = await decide(Part("rehearsal", "rehearsal", gates=tuple(gates)), environment)
        except Exception as error:  # noqa: BLE001 - a gate that cannot be decided does not hold
            logger.warning("Availability of a rehearsal gate could not be decided: %s", error)
            return False
        return decision.is_available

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

    # -- /.cratis/availability/model ----------------------------------------------------------------------------

    def model(self, context: ArcContext | None = None) -> dict[str, Any]:
        """What ``GET /.cratis/availability/model`` answers: the vocabulary, the overrides of the request, and the
        entries and manifest version overrides are encoded against."""
        manifest = self.override_manifest
        overrides = self.layers(context).overrides if context is not None else AvailabilityOverrides()
        return {
            "overrides": overrides.to_wire(),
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
            "manifestVersion": manifest.version,
            "entries": list(manifest.entries),
        }

    async def _model_route(self, request: Request, host: ArcHost) -> Response | None:
        if host.arc.options.introspection_mode is False:
            return None
        context = await host.context_or_401(request)
        if not isinstance(context, ArcContext):
            return context
        denied = host.discovery_allowed(context)
        if denied is not None:
            return denied
        return host.json(context, request, 200, self.model(context), **{"Cache-Control": "no-store, private"})
