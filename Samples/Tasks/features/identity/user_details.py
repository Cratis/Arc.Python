# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity details of the signed-in user."""

from __future__ import annotations

from cratis_arc import IdentityContext, identity_details_provider
from pydantic import BaseModel


class UserDetails(BaseModel):
    """What the frontend knows about the signed-in user, beyond who they are."""

    display_name: str
    tenant: str


@identity_details_provider
def provide(context: IdentityContext) -> UserDetails:
    """Presentation data for the UI, never an authorization decision."""
    return UserDetails(display_name=context.name or context.id, tenant=context.tenant_id)
