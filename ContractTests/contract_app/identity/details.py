# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity details provider."""

from __future__ import annotations

from pydantic import BaseModel

from cratis_arc import IdentityContext, identity_details_provider


class UserDetails(BaseModel):
    """What the frontend knows about the signed-in user."""

    display_name: str
    tenant: str
    favorite_categories: list[str] = []


@identity_details_provider
def provide(context: IdentityContext) -> UserDetails:
    return UserDetails(display_name=context.name, tenant=context.tenant_id)
