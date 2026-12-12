# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""``GET /.cratis/rehearsals/selectable``: AuthProxy confirms a selection with the caller's identity.

``?purpose=select|revalidate[&rehearsal=<Name>]`` answers ``{"rehearsals": [...], "overridePermission": "..."}``.
It requires an authenticated caller and is served only when rehearsal switching or an override permission is on.
``purpose`` lets the application audit only real changes: a confirmed or refused selection, a refused revalidation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..auditing import AuditAction, AuditRecord, record_audit
from .model import is_valid_rehearsal_name
from .switching import SelectableRehearsals, is_selection_offered, selectable_rehearsals

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response

    from ..context import ArcContext
    from ..hosting.asgi import ArcHost

__all__ = ["LIST_ROUTE", "SELECTABLE_ROUTE", "audit_selection", "selectable_route"]

LIST_ROUTE = "/.cratis/rehearsals"
SELECTABLE_ROUTE = "/.cratis/rehearsals/selectable"
PURPOSES = ("select", "revalidate")
NO_STORE = {"Cache-Control": "no-store, private", "Vary": "cookie"}


async def audit_selection(
    context: ArcContext, purpose: str, requested: str | None, selectable: SelectableRehearsals
) -> None:
    """Audit a confirmation: a confirmed or refused ``select``, and a refused ``revalidate``."""
    if requested is None or not requested.strip():
        return
    confirmed = any(name.lower() == requested.lower() for name in selectable.rehearsals)
    action = {
        ("select", True): AuditAction.REHEARSAL_SELECTION_CONFIRMED,
        ("select", False): AuditAction.REHEARSAL_SELECTION_REFUSED,
        ("revalidate", False): AuditAction.REHEARSAL_REVALIDATION_REFUSED,
    }.get((purpose, confirmed))
    if action is None:
        return
    principal = context.principal
    await record_audit(
        context.arc,
        AuditRecord(
            action,
            (principal.id or principal.name or None) if principal.is_authenticated else None,
            context.tenant_id,
            # Only a valid name is recorded, so a caller cannot write arbitrary text into the audit trail.
            requested if is_valid_rehearsal_name(requested) else None,
            selectable.override_permission.value,
        ),
    )


async def selectable_route(request: Request, host: ArcHost) -> Response | None:
    from starlette.responses import Response

    if not is_selection_offered(host.arc.options.switching):
        return None
    context = await host.context_or_401(request)
    if isinstance(context, Response):
        return context
    if not context.principal.is_authenticated:
        return host.json(context, request, 401, {"message": "Authentication is required."}, **NO_STORE)
    purpose = request.query_params.get("purpose")
    if purpose not in PURPOSES:
        return Response(status_code=400, headers=NO_STORE)
    selectable = await selectable_rehearsals(host.arc, context.principal)
    await audit_selection(context, purpose, request.query_params.get("rehearsal"), selectable)
    return host.json(context, request, 200, selectable.to_wire(), **NO_STORE)
