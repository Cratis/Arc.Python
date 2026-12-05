# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Tenant resolution: which tenant a request is for.

A resolver only *selects*. A header, a query value or a host is chosen by the caller, so none of them proves the
caller belongs to the tenant; check membership in a policy. The resolved tenant selects the Chronicle namespace
and the MongoDB database.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

from .context import DEFAULT_TENANT, Principal

__all__ = ["TenancyOptions", "TenantRequest", "TenantResolver", "resolve_tenant"]


@dataclass(frozen=True)
class TenantRequest:
    """What a resolver can read: headers (lower-cased names), query parameters, host and the principal."""

    headers: Mapping[str, str]
    query: Mapping[str, str]
    host: str
    principal: Principal


class TenantResolver(Protocol):
    def __call__(self, request: TenantRequest) -> str | None: ...


@dataclass(frozen=True)
class TenancyOptions:
    """How the tenant of a request is selected.

    ``resolver``: ``"header"`` (default), ``"query"``, ``"claim"``, ``"subdomain"``, ``"fixed"``,
    ``"development"``, or a callable ``(TenantRequest) -> str | None``.
    """

    resolver: Literal["header", "query", "claim", "subdomain", "fixed", "development"] | TenantResolver = "header"
    header: str = "x-cratis-tenant-id"
    query_parameter: str = "tenantId"
    claim_type: str = "tenant_id"
    base_domain: str = ""
    tenant_id: str = "development"

    def __post_init__(self) -> None:
        if self.resolver == "subdomain" and not self.base_domain.strip(". "):
            raise ValueError("The subdomain tenant resolver needs a base_domain")


def _header(options: TenancyOptions, request: TenantRequest) -> str | None:
    return request.headers.get(options.header.lower()) or None


def resolve_tenant(options: TenancyOptions, request: TenantRequest) -> str:
    """The tenant of a request; :data:`DEFAULT_TENANT` when nothing selects one."""
    resolver = options.resolver
    tenant: str | None
    if callable(resolver):
        tenant = resolver(request)
    elif resolver == "header":
        tenant = _header(options, request)
    elif resolver == "query":
        tenant = request.query.get(options.query_parameter) or None
    elif resolver == "claim":
        tenant = request.principal.claim(options.claim_type) if request.principal.is_authenticated else None
    elif resolver == "subdomain":
        host = request.host.split(":")[0].lower()
        base = options.base_domain.strip(". ").lower()
        tenant = None
        if host.endswith("." + base):
            label = host[: -(len(base) + 1)]
            if label and "." not in label:
                tenant = label
        tenant = tenant or _header(options, request)
    else:
        tenant = options.tenant_id
    tenant = (tenant or "").strip()
    return tenant or DEFAULT_TENANT
