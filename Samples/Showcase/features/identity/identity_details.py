# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity details behind /.cratis/me: presentation data for the UI, never an authorization decision."""

from __future__ import annotations

from cratis_arc import DEFAULT_TENANT, IdentityContext, identity_details_provider
from pydantic import BaseModel


class IdentityDetails(BaseModel):
    """What the web app knows about the signed-in user, beyond who they are."""

    display_name: str
    tenant: str


@identity_details_provider
def provide(context: IdentityContext) -> IdentityDetails:
    """The provider is given the tenant of the request, so a real one can read tenant-scoped data."""
    tenant = context.tenant_id if context.tenant_id != DEFAULT_TENANT else "Default"
    return IdentityDetails(display_name=f"Hello, {context.name or context.id}", tenant=tenant)
