# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Rehearsals: stages inside the production deployment where an authorized caller tries things out.

The application declares them, a caller selects one per request with ``x-cratis-rehearsal``, and every request runs
in production unless it asks for a rehearsal::

    arc.with_rehearsal("Staging", description="Against partners' test systems", available_for="Rehearsers",
                       authorize="RehearsalUsers", grants=["Preview"], suspends=["Payments/Settlement"])

A rehearsal has its own configuration (``rehearsals:<Name>:<key>``, falling back to production) and an availability
preset (audiences it grants, parts it suspends), on top of which a caller may send availability overrides.
"""

from .configuration import REHEARSALS_KEY, PerRehearsal, RehearsalConfiguration, bind_options
from .model import (
    PRODUCTION,
    RESERVED_NAMES,
    DuplicateRehearsal,
    InvalidRehearsalName,
    OverridePermission,
    Rehearsal,
    RehearsalAccess,
    RehearsalContext,
    RehearsalGates,
    RehearsalOverrides,
    Rehearsals,
    RehearsalTrust,
    is_valid_rehearsal_name,
    physical_name,
)
from .overlays import (
    PRODUCTION_OVERLAY,
    ReadModelOverlay,
    ReadModelOverlayLayer,
    branch_suffix_for,
    current_read_model_overlay,
    enter_read_model_overlay,
)
from .resolution import (
    AVAILABILITY_OVERRIDE_PERMISSION_HEADER,
    AVAILABILITY_OVERRIDES_HEADER,
    BRANCH_HEADER,
    EXPECTED_REHEARSAL_HEADER,
    REHEARSAL_HEADER,
    RehearsalRefusal,
    RehearsalResolution,
    current_rehearsal,
    detached_context,
    resolve_rehearsal,
)
from .switching import (
    GatesSwitchingPolicy,
    SelectableRehearsals,
    SwitchingOptions,
    SwitchingPolicy,
    SwitchingStatus,
    selectable_rehearsals,
    switching_status,
)

__all__ = [
    "AVAILABILITY_OVERRIDES_HEADER",
    "AVAILABILITY_OVERRIDE_PERMISSION_HEADER",
    "BRANCH_HEADER",
    "EXPECTED_REHEARSAL_HEADER",
    "PRODUCTION",
    "PRODUCTION_OVERLAY",
    "REHEARSALS_KEY",
    "REHEARSAL_HEADER",
    "RESERVED_NAMES",
    "DuplicateRehearsal",
    "GatesSwitchingPolicy",
    "InvalidRehearsalName",
    "OverridePermission",
    "PerRehearsal",
    "ReadModelOverlay",
    "ReadModelOverlayLayer",
    "Rehearsal",
    "RehearsalAccess",
    "RehearsalConfiguration",
    "RehearsalContext",
    "RehearsalGates",
    "RehearsalOverrides",
    "RehearsalRefusal",
    "RehearsalResolution",
    "RehearsalTrust",
    "Rehearsals",
    "SelectableRehearsals",
    "SwitchingOptions",
    "SwitchingPolicy",
    "SwitchingStatus",
    "bind_options",
    "branch_suffix_for",
    "current_read_model_overlay",
    "current_rehearsal",
    "detached_context",
    "enter_read_model_overlay",
    "is_valid_rehearsal_name",
    "physical_name",
    "resolve_rehearsal",
    "selectable_rehearsals",
    "switching_status",
]
