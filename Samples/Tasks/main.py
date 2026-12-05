# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The Tasks application: the smallest Arc for Python app. No database, no Chronicle."""

from __future__ import annotations

import os

from cratis_arc import DEFAULT_TENANT, Arc, ArcOptions, DevelopmentTenant, DevelopmentUser

from features.tasks.tasks import Tasks


def create_app(environment: str | None = None) -> Arc:
    """A new Tasks application with its own in-memory storage."""
    options = ArcOptions(environment=environment or os.environ.get("CRATIS_ENVIRONMENT", "Development"))
    arc = Arc("Tasks", packages=["features"], options=options)
    arc.services.add_singleton(Tasks, Tasks())
    arc.development_users([DevelopmentUser("ada", "Ada Lovelace", roles=["User"])])
    arc.development_tenants([DevelopmentTenant(DEFAULT_TENANT, "Default")])
    return arc


arc = create_app()
app = arc.asgi()
