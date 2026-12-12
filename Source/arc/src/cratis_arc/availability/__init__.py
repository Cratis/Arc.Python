# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Availability: which parts of an application (commands and queries, grouped in modules, features and slices) exist
for the caller in front of you. The same model as Arc on .NET, Arc for Elixir and Screenplay: audiences, blocks
(``for``, ``not``, ``with``, ``when``), gates on modules, features, slices, commands and queries, and suspension.

It is one gate and it runs first, before filters, authorization, binding and validation:

* available: the request continues;
* not available, or unknown: not authorized, reason ``NotAvailable``, HTTP 403;
* suspended: not authorized, reason ``Suspended``, HTTP 403;
* the decision could not be made (a store is down): retryable, HTTP 503, never a denial.

::

    definition = Availability().audience("Plus").block("Paid", for_="Plus").scope("Library.Fleet", with_="Paid")

    @available(for_="Plus", when=Condition.equal("arguments.vesselId", "v-17"))
    @command
    class DockVessel(BaseModel): ...

    memory = InMemoryAvailability()
    arc.use(AvailabilityExtension(definition=definition, audience_source=memory, suspension_source=memory))
"""

from .condition import ABSENT, Condition, NamedCondition, Outcome
from .declaration import available, gate_of
from .definition import Availability, ContextValue
from .engine import UNDECIDED, AvailabilityFailure, Decision, DecisionKind, Environment, Part, decide
from .extension import AvailabilityExtension, AvailabilityLayers
from .manifest import ManifestError, build_manifest, decode, write_manifest
from .overrides import (
    AvailabilityOverrides,
    AvailabilitySwitch,
    OverrideDecodeError,
    OverrideDecodeFailure,
    OverrideManifest,
    decode_overrides,
    encode_overrides,
)
from .parts import AvailableParts, UnavailablePart
from .sources import AudienceSource, AudienceSubject, InMemoryAvailability, SuspensionSource

__all__ = [
    "ABSENT",
    "UNDECIDED",
    "AudienceSource",
    "AudienceSubject",
    "Availability",
    "AvailabilityExtension",
    "AvailabilityFailure",
    "AvailabilityLayers",
    "AvailabilityOverrides",
    "AvailabilitySwitch",
    "AvailableParts",
    "Condition",
    "ContextValue",
    "Decision",
    "DecisionKind",
    "Environment",
    "InMemoryAvailability",
    "ManifestError",
    "NamedCondition",
    "Outcome",
    "OverrideDecodeError",
    "OverrideDecodeFailure",
    "OverrideManifest",
    "Part",
    "SuspensionSource",
    "UnavailablePart",
    "available",
    "build_manifest",
    "decide",
    "decode",
    "decode_overrides",
    "encode_overrides",
    "gate_of",
    "write_manifest",
]
