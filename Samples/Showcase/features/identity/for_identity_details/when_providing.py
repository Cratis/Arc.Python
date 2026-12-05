# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity details of a signed-in user, in a tenant."""

import base64
import json

from cratis_arc import Arc
from starlette.testclient import TestClient


def principal(user_id: str, name: str) -> str:
    document = {"identityProvider": "demo", "userId": user_id, "userDetails": name, "userRoles": [], "claims": []}
    return base64.b64encode(json.dumps(document).encode()).decode()


def test_me_greets_the_caller_and_names_the_tenant(arc: Arc) -> None:
    client = TestClient(arc.asgi())

    default = client.get("/.cratis/me", headers={"x-ms-client-principal": principal("demo-user", "Demo User")})
    acme = client.get(
        "/.cratis/me",
        headers={"x-ms-client-principal": principal("demo-user", "Demo User"), "x-cratis-tenant-id": "acme"},
    )

    assert default.json()["details"] == {"displayName": "Hello, Demo User", "tenant": "Default"}
    assert acme.json()["details"] == {"displayName": "Hello, Demo User", "tenant": "acme"}
