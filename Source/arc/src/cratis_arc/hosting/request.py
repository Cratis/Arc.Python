# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Turning an HTTP request or WebSocket handshake into an :class:`~cratis_arc.ArcContext`."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from starlette.requests import HTTPConnection

from ..authentication import AuthenticationRequest, authenticate
from ..context import ArcContext, QueryContext
from ..forwarded_identity_hop import client_certificate_chain_of
from ..rehearsals.resolution import (
    AVAILABILITY_OVERRIDES_HEADER,
    EXPECTED_REHEARSAL_HEADER,
    REHEARSAL_HEADER,
    admit,
    expected_rehearsal_mismatch,
    resolve_rehearsal,
)
from ..results import Paging, SortDirection, Sorting
from ..tenancy import TenantRequest, resolve_tenant

if TYPE_CHECKING:
    from ..application import Arc

__all__ = [
    "RESERVED_QUERY_KEYS",
    "AuthenticationFailed",
    "RehearsalMismatch",
    "RehearsalRefused",
    "build_context",
    "correlation_of",
    "query_context_from",
]

RESERVED_QUERY_KEYS = {"page", "pagesize", "sortby", "sortdirection", "waitforfirstresult", "waitforfirstresulttimeout"}


def correlation_of(arc: Arc, headers: Mapping[str, str]) -> uuid.UUID:
    """The inbound correlation id when it is a valid, non-zero UUID; a new one otherwise."""
    raw = headers.get(arc.options.correlation_header.lower(), "")
    try:
        value = uuid.UUID(raw.strip())
    except (ValueError, AttributeError):
        return uuid.uuid4()
    return value if value.int != 0 else uuid.uuid4()


@dataclass
class AuthenticationFailed:
    """The request cannot run: the caller could not be authenticated. A WebSocket handshake is closed."""

    correlation_id: uuid.UUID


@dataclass
class RehearsalRefused(AuthenticationFailed):
    """The request asks for a rehearsal it may not use: refused with ``403`` and ``{"refusal": ...}``, never run in
    production instead."""

    refusal: str = "forbidden"


@dataclass
class RehearsalMismatch(AuthenticationFailed):
    """The request runs in another rehearsal than its ``x-cratis-expected-rehearsal`` states: refused with ``409`` and
    ``{"refusal": "rehearsal-mismatch", "effective": ...}`` before any handler runs."""

    effective: str = "production"


def _allowed_severity(headers: Mapping[str, str]) -> int | None:
    raw = headers.get("x-allowed-severity")
    if raw is None:
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    if value < 0 or value > 3:
        return None
    return value


def _raw_target(connection: HTTPConnection) -> str | None:
    raw = connection.scope.get("raw_path")
    if isinstance(raw, bytes):
        return raw.decode("latin-1")
    return None


async def build_context(arc: Arc, connection: HTTPConnection) -> ArcContext | AuthenticationFailed:
    """Authenticate, correlate and resolve the tenant and the rehearsal of a request or a WebSocket handshake."""
    headers = {k.lower(): v for k, v in connection.headers.items()}
    correlation_id = correlation_of(arc, headers)
    query = {k: v for k, v in connection.query_params.items()}
    result = await authenticate(
        arc.authentication_handlers,
        AuthenticationRequest(
            headers=headers,
            cookies=dict(connection.cookies),
            query=query,
            path=connection.url.path,
            method=connection.scope.get("method", "GET"),
            raw_headers=[(k.decode("latin-1"), v.decode("latin-1")) for k, v in connection.headers.raw],
            raw_target=_raw_target(connection),
            client_certificate_chain=client_certificate_chain_of(connection.scope),
        ),
        transformations=arc.claims_transformations,
        roles_providers=arc.roles_providers,
    )
    if result.outcome == "failed":
        return AuthenticationFailed(correlation_id)
    host = headers.get("host", "")
    tenant = resolve_tenant(
        arc.options.tenancy, TenantRequest(headers=headers, query=query, host=host, principal=result.principal)
    )
    context = ArcContext(
        arc=arc,
        correlation_id=correlation_id,
        tenant_id=tenant,
        principal=result.principal,
        headers=headers,
        allowed_severity=_allowed_severity(headers),
    )
    resolution = await resolve_rehearsal(
        arc,
        connection.headers.getlist(REHEARSAL_HEADER),
        connection.headers.getlist(AVAILABILITY_OVERRIDES_HEADER),
        context,
        result.rehearsal_proof,
    )
    if resolution.context is not None:
        expected = connection.headers.getlist(EXPECTED_REHEARSAL_HEADER)
        effective = expected_rehearsal_mismatch(expected, resolution.context)
        if effective is not None:
            return RehearsalMismatch(correlation_id, effective)
    if not await admit(arc, resolution, context, connection.url.path) or resolution.context is None:
        refusal = resolution.refusal.wire if resolution.refusal is not None else "forbidden"
        return RehearsalRefused(correlation_id, refusal)
    context.rehearsal = resolution.context
    return context


def _int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def query_context_from(
    page: Any = None, page_size: Any = None, sort_by: Any = None, sort_direction: Any = None
) -> tuple[QueryContext, str | None]:
    """A query context from the reserved paging and sorting values. Returns an error for a bad direction."""
    direction = SortDirection.ASCENDING
    if sort_direction not in (None, ""):
        parsed = SortDirection.parse(str(sort_direction))
        if parsed is None:
            return QueryContext(), f"'{sort_direction}' is not a sort direction"
        direction = parsed
    context = QueryContext(
        paging=Paging(page=_int(page), page_size=_int(page_size)),
        sorting=Sorting(field=str(sort_by or ""), direction=direction),
    )
    return context, None


def split_query_string(params: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Split query-string parameters into reserved keys (lower-cased) and arguments."""
    reserved: dict[str, str] = {}
    arguments: dict[str, str] = {}
    for key, value in params.items():
        if key.lower() in RESERVED_QUERY_KEYS:
            reserved[key.lower()] = value
        else:
            arguments[key] = value
    return reserved, arguments
