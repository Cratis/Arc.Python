# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The Library application: event sourced on Chronicle, with the read models Chronicle projects into MongoDB.

* Commands return events; the Chronicle extension appends them to the event log of the tenant's namespace.
* Chronicle projects the events into read models in its MongoDB, in the database named like the event store
  (``library``, and ``library+<tenant>`` for other namespaces). The queries read and observe them there with the
  MongoDB extension, whose database naming lines up, so the lists in the web app update live.
* Borrowing books is a Plus feature: the availability extension hides it from callers without the Plus audience.

Configuration: ``CHRONICLE_URL`` (``chronicle://localhost:35000``) and ``CHRONICLE_MONGODB_URL``, the MongoDB that
Chronicle projects into (``mongodb://localhost:27017/?directConnection=true``, the one in the development image).
"""

from __future__ import annotations

import os
from pathlib import Path

from cratis_arc import DEFAULT_TENANT, Arc, ArcOptions, DevelopmentTenant, DevelopmentUser
from cratis_arc.availability import Availability, AvailabilityExtension, InMemoryAvailability
from cratis_arc_chronicle import Chronicle
from cratis_arc_mongodb import MongoDB

from cookie_identity import CookieIdentity
from spa import serve_web_app

EVENT_STORE = "library"
CHRONICLE_URL = os.environ.get("CHRONICLE_URL", "chronicle://localhost:35000")
CHRONICLE_MONGODB_URL = os.environ.get("CHRONICLE_MONGODB_URL", "mongodb://localhost:27017/?directConnection=true")

# Who the development tools (the web app's user picker, Lens) can sign in as. Demonstration only.
USERS = [
    DevelopmentUser("ada", "Ada (librarian, Plus)", roles=["Librarian"]),
    DevelopmentUser("grace", "Grace (Plus member)"),
    DevelopmentUser("bob", "Bob (member)"),
]
PLUS_MEMBERS = ["ada", "grace"]


def create_app(
    *,
    chronicle: Chronicle | None = None,
    mongodb: MongoDB | None = None,
    availability: InMemoryAvailability | None = None,
) -> Arc:
    """A new Library application. Tests pass fakes for Chronicle and their own MongoDB."""
    options = ArcOptions(environment=os.environ.get("CRATIS_ENVIRONMENT", "Development"))
    arc = Arc("Library", packages=["features"], options=options)
    arc.use(chronicle or Chronicle(CHRONICLE_URL, event_store=EVENT_STORE))
    arc.use(mongodb or MongoDB(url=CHRONICLE_MONGODB_URL, database=EVENT_STORE))
    if availability is None:
        availability = InMemoryAvailability()
        for user in PLUS_MEMBERS:
            availability.grant("Plus", user=user)
    definition = Availability().audience("Plus", "Members who can borrow books")
    arc.use(AvailabilityExtension(definition=definition, audience_source=availability, suspension_source=availability))
    arc.development_users(USERS)
    arc.development_tenants([DevelopmentTenant(DEFAULT_TENANT, "Default")])
    serve_web_app(arc, Path(__file__).resolve().parent / "web" / "dist")
    return arc


arc = create_app()
app = CookieIdentity(arc.asgi())
