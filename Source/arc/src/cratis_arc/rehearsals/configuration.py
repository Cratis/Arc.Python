# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Configuration per rehearsal, always falling back to production.

A rehearsal's values live beside the production key, under ``rehearsals:<Name>:<key>``::

    configuration = RehearsalConfiguration({
        "PartnerApi": {"BaseUrl": "https://api.partner.com", "Timeout": 30},
        "rehearsals": {"Staging": {"PartnerApi": {"BaseUrl": "https://sandbox.partner.com"}}},
    })
    configuration.section("PartnerApi", "Staging")  # {"BaseUrl": "https://sandbox.partner.com", "Timeout": 30}

Keys are matched without regard to case, as rehearsal names are. Keys of a path are separated by ``:``.
"""

from __future__ import annotations

import dataclasses
import inspect
import logging
import os
import threading
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Generic, TypeVar

if TYPE_CHECKING:
    from ..application import Arc

__all__ = ["REHEARSALS_KEY", "PerRehearsal", "RehearsalConfiguration", "bind_options"]

logger = logging.getLogger("cratis_arc.rehearsals")

REHEARSALS_KEY = "rehearsals"
SEPARATOR = ":"

T = TypeVar("T")


def _child(mapping: Mapping[str, Any], key: str) -> Any:
    if key in mapping:
        return mapping[key]
    lowered = key.lower()
    for candidate, value in mapping.items():
        if isinstance(candidate, str) and candidate.lower() == lowered:
            return value
    return None


def _at(mapping: Any, path: str) -> Any:
    current = mapping
    for key in (k for k in path.split(SEPARATOR) if k):
        if not isinstance(current, Mapping):
            return None
        current = _child(current, key)
    return current


def _merged(production: Any, rehearsal: Any) -> Any:
    """``rehearsal`` on top of ``production``: mappings merge key by key, anything else replaces."""
    if rehearsal is None:
        return production
    if not isinstance(rehearsal, Mapping) or not isinstance(production, Mapping):
        return rehearsal
    result: dict[str, Any] = dict(production)
    for key, value in rehearsal.items():
        existing = next((k for k in result if isinstance(k, str) and k.lower() == str(key).lower()), key)
        result[existing] = _merged(result.get(existing), value)
    return result


class RehearsalConfiguration:
    """Values for production with rehearsal overrides at ``rehearsals:<Name>:<key>``.

    Args:
        values: The configuration, a nested mapping such as one loaded from JSON or TOML.
    """

    def __init__(self, values: Mapping[str, Any] | None = None) -> None:
        self.values: Mapping[str, Any] = values or {}

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None, prefix: str = "") -> RehearsalConfiguration:
        """Configuration from environment variables, with ``__`` between keys as Arc on .NET reads them:
        ``PartnerApi__BaseUrl`` and ``rehearsals__Staging__PartnerApi__BaseUrl``. Only variables starting with
        ``prefix`` are read, without it."""
        source = os.environ if environ is None else environ
        values: dict[str, Any] = {}
        for name, value in source.items():
            if prefix and not name.startswith(prefix):
                continue
            keys = [k for k in name[len(prefix) :].split("__") if k]
            if not keys:
                continue
            target = values
            for key in keys[:-1]:
                existing = _child(target, key)
                if not isinstance(existing, dict):
                    existing = {}
                    target[key] = existing
                target = existing
            target[keys[-1]] = value
        return cls(values)

    def _rehearsal_values(self, rehearsal: str | None) -> Any:
        if rehearsal is None:
            return None
        rehearsals = _child(self.values, REHEARSALS_KEY)
        return _child(rehearsals, rehearsal) if isinstance(rehearsals, Mapping) else None

    def get(self, key: str, rehearsal: str | None = None, default: Any = None) -> Any:
        """The value at ``key`` (``"PartnerApi:BaseUrl"``) for ``rehearsal``, else production's, else ``default``.
        A section is returned merged, as :meth:`section` returns it."""
        production = _at(self.values, key)
        own = _at(self._rehearsal_values(rehearsal), key)
        value = _merged(production, own)
        return default if value is None else value

    def section(self, key: str, rehearsal: str | None = None) -> dict[str, Any]:
        """The section at ``key`` for ``rehearsal``: its own values on top of production's, key by key."""
        value = self.get(key, rehearsal)
        return dict(value) if isinstance(value, Mapping) else {}

    def has_own(self, key: str, rehearsal: str) -> bool:
        """Whether ``rehearsal`` sets anything of its own at ``key``."""
        return _at(self._rehearsal_values(rehearsal), key) is not None


def _normalized(name: str) -> str:
    return name.replace("_", "").replace("-", "").lower()


def _matching(fields: list[str], section: Mapping[str, Any]) -> dict[str, Any]:
    by_key = {_normalized(str(k)): v for k, v in section.items()}
    return {name: by_key[_normalized(name)] for name in fields if _normalized(name) in by_key}


def bind_options(options_type: type[T], section: Mapping[str, Any]) -> T:
    """Bind a section to an options type: a Pydantic model, a dataclass, or a class taking keyword arguments.
    Keys match fields without regard to case, underscores or dashes (``BaseUrl`` binds ``base_url``)."""
    model_fields = getattr(options_type, "model_fields", None)
    if isinstance(model_fields, dict) and hasattr(options_type, "model_validate"):
        return options_type.model_validate(_matching(list(model_fields), section))  # type: ignore[attr-defined, no-any-return]
    if dataclasses.is_dataclass(options_type):
        names = [f.name for f in dataclasses.fields(options_type) if f.init]
        return options_type(**_matching(names, section))
    try:
        parameters = [
            p.name
            for p in inspect.signature(options_type).parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        ]
    except (TypeError, ValueError):
        parameters = []
    return options_type(**_matching(parameters, section))


class PerRehearsal(Generic[T]):
    """One instance of a service per rehearsal, each created once from the section as that rehearsal sees it.

    Resolving the service in a handler gives the instance of the rehearsal the operation runs in; ask this for the
    instance of any declared rehearsal, such as the one of an event a reactor handles.
    """

    def __init__(self, arc: Arc, service: type[T], section: str, factory: Callable[[dict[str, Any]], T]) -> None:
        self.arc = arc
        self.service = service
        self.section = section
        self.factory = factory
        self._instances: dict[str | None, T] = {}
        self._lock = threading.Lock()

    def for_rehearsal(self, name: str | None) -> T:
        """The instance of the rehearsal ``name``, or of production for ``None``.

        Raises:
            KeyError: No rehearsal of that name is declared.
        """
        key: str | None = None
        if name is not None:
            rehearsal = self.arc.rehearsals.get(name)
            if rehearsal is None:
                raise KeyError(f"No rehearsal '{name}' is declared")
            key = rehearsal.name
        with self._lock:
            if key not in self._instances:
                self._instances[key] = self.factory(self.arc.configuration.section(self.section, key))
            return self._instances[key]

    @property
    def production(self) -> T:
        return self.for_rehearsal(None)

    @property
    def current(self) -> T:
        """The instance of the rehearsal the current work runs in."""
        from .resolution import current_rehearsal

        return self.for_rehearsal(current_rehearsal().name)

    def missing(self) -> list[str]:
        """The declared rehearsals without a section of their own, which use production's configuration."""
        return [r.name for r in self.arc.rehearsals if not self.arc.configuration.has_own(self.section, r.name)]

    async def close(self) -> None:
        """Close every instance created that can be closed (``aclose`` or ``close``)."""
        with self._lock:
            instances = list(self._instances.values())
            self._instances.clear()
        for instance in instances:
            closer = getattr(instance, "aclose", None) or getattr(instance, "close", None)
            if not callable(closer):
                continue
            try:
                result = closer()
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001
                logger.exception("Closing the %s of a rehearsal failed", self.service.__qualname__)
