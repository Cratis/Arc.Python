# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Cratis Arc on Cratis Chronicle: commands append the events they return, and read the read models Chronicle builds.

>>> from cratis_arc import Arc
>>> from cratis_arc_chronicle import Chronicle
>>> arc = Arc("Library", packages=["library"])  # doctest: +SKIP
>>> arc.use(Chronicle("chronicle://localhost:35000", "library"))  # doctest: +SKIP
"""

from importlib.metadata import PackageNotFoundError, version

from cratis_arc.responses import register_handled_type

from .appending import (
    COMMAND_CAUSATION,
    EventsResponseHandler,
    ForEventSource,
    Schedule,
    event_source_id_for,
    is_appendable,
)
from .auditing import ChronicleAudit
from .branches import (
    BranchCannotStartInABranch,
    Branches,
    BranchOfAnotherNamespace,
    branch_read_model_overlay,
    entered_branch,
)
from .event_model import event_model_contribution
from .extension import Chronicle, ClientEventStores, EventStoreProvider, artifacts_of, default_namespace_for_tenant
from .resolution import ReadModelInstanceNotFoundError, is_chronicle_read_model

# Events (and ForEventSource) a handler returns are appended, so descriptors and proxies leave them out of responses.
register_handled_type(is_appendable)

try:
    __version__ = version("cratis-arc-chronicle")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.0.0"

__all__ = [
    "BranchCannotStartInABranch",
    "BranchOfAnotherNamespace",
    "Branches",
    "COMMAND_CAUSATION",
    "Chronicle",
    "ChronicleAudit",
    "ClientEventStores",
    "EventStoreProvider",
    "EventsResponseHandler",
    "ForEventSource",
    "Schedule",
    "ReadModelInstanceNotFoundError",
    "__version__",
    "artifacts_of",
    "branch_read_model_overlay",
    "default_namespace_for_tenant",
    "entered_branch",
    "event_model_contribution",
    "event_source_id_for",
    "is_appendable",
    "is_chronicle_read_model",
]
