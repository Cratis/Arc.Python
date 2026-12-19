# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""What command handlers, validators, ``provide`` and queries can ask Chronicle for, by annotation.

* ``EventStore``, ``ReadModels`` and ``EventSequence`` (the event log): of the tenant's namespace, in a rehearsal the
  rehearsal's and in an entered branch the branch's.
* :class:`~cratis_arc_chronicle.Branches` (or the client's ``Branches``): the branches of the tenant's namespace.
* A read model class built by a reducer or projection (or declared with Chronicle's ``@read_model``), in a command:
  the instance for the command's event source id, read from the tenant's namespace. Annotate it ``Book | None`` and
  reject the command when it is ``None``; a non-optional read model that does not exist fails the command with
  ``dependencyUnavailable``. A command without a key (missing or blank) fails with ``dependencyUnavailable`` even when
  the read model is optional. Only into the parameters of the command's own functions (``provide``, validators and
  ``handle``): a query performed from inside the handler, work it starts and anything after the command do not get it.
"""

from __future__ import annotations

import types
import typing
from typing import TYPE_CHECKING, Any, Union, get_args, get_origin

from cratis_arc import ArcContext, Services
from cratis_arc.services import Deferred, UnresolvedDependencyError
from cratis_chronicle import EventSequence, EventStore
from cratis_chronicle.branches import Branches as ChronicleBranches
from cratis_chronicle.projections import registered_projections
from cratis_chronicle.read_models import ReadModels
from cratis_chronicle.reducers import registered_reducers

from .appending import event_source_id_for
from .branches import Branches

if TYPE_CHECKING:
    from .extension import Chronicle

__all__ = ["ReadModelInstanceNotFoundError", "is_chronicle_read_model", "resolve"]

_READ_MODEL_CACHE = "cratis_arc_chronicle.read_models"


class ReadModelInstanceNotFoundError(UnresolvedDependencyError):
    """A command asked for a read model that does not exist for its event source id."""

    def __init__(self, read_model: type, key: str | None) -> None:
        super().__init__(read_model, f"no instance for key '{key}'" if key else "the command has no key")
        self.key = key


def is_chronicle_read_model(cls: Any) -> bool:
    """Whether ``cls`` is a read model Chronicle builds: of a reducer or projection, or declared ``@read_model``."""
    if not isinstance(cls, type):
        return False
    if "__chronicle_read_model__" in cls.__dict__:
        return True
    return any(d.read_model is cls for d in registered_reducers().values()) or any(
        d.read_model is cls for d in registered_projections().values()
    )


def _optional(annotation: Any) -> tuple[Any, bool]:
    if get_origin(annotation) is typing.Annotated:
        annotation = get_args(annotation)[0]
    origin = get_origin(annotation)
    if origin is Union or origin is types.UnionType:
        arguments = [a for a in get_args(annotation) if a is not type(None)]
        if len(arguments) == 1 and len(arguments) < len(get_args(annotation)):
            return arguments[0], True
    return annotation, False


def resolve(chronicle: Chronicle, annotation: Any, context: ArcContext) -> Any:
    """The service resolver the extension registers."""
    if annotation is EventStore:
        return Deferred(lambda: chronicle.event_store_for(context))
    if annotation is ReadModels:
        return Deferred(lambda: _attribute(chronicle, context, "read_models"))
    if annotation is EventSequence:
        return Deferred(lambda: _attribute(chronicle, context, "event_log"))
    if annotation is Branches or annotation is ChronicleBranches:
        return Branches(chronicle, context)
    read_model, optional = _optional(annotation)
    if not is_chronicle_read_model(read_model):
        return Services.NOT_RESOLVED
    from .extension import current_command

    command_context = current_command(context)
    if command_context is None or command_context.command is None:
        return Services.NOT_RESOLVED
    key = event_source_id_for(command_context.command, command_context.descriptor)

    async def fetch() -> Any:
        if key is None or not key.strip():
            # Nothing can be read without the command's own key, so even an optional read model refuses the command
            # instead of standing in for a read that never happened.
            raise ReadModelInstanceNotFoundError(read_model, None)
        cache: dict[tuple[type, str | None], Any] = context.items.setdefault(_READ_MODEL_CACHE, {})
        if (read_model, key) not in cache:
            store = await chronicle.event_store_for(context)
            cache[(read_model, key)] = await store.read_models.get_instance_by_key(read_model, key)
        instance = cache[(read_model, key)]
        if instance is None and not optional:
            raise ReadModelInstanceNotFoundError(read_model, key)
        return instance

    return Deferred(fetch)


async def _attribute(chronicle: Chronicle, context: ArcContext, name: str) -> Any:
    return getattr(await chronicle.event_store_for(context), name)
