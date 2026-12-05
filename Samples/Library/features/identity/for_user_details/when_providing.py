# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity details of a signed-in user."""

import base64
import json

from cratis_arc import Arc
from starlette.testclient import TestClient


def principal(user_id: str, name: str, roles: list[str]) -> str:
    document = {"identityProvider": "aad", "userId": user_id, "userDetails": name, "userRoles": roles, "claims": []}
    return base64.b64encode(json.dumps(document).encode()).decode()


def test_me_says_whether_the_caller_is_a_librarian(arc: Arc) -> None:
    client = TestClient(arc.asgi())

    librarian = client.get("/.cratis/me", headers={"x-ms-client-principal": principal("ada", "Ada", ["Librarian"])})
    member = client.get("/.cratis/me", headers={"x-ms-client-principal": principal("bob", "Bob", [])})

    assert librarian.json()["details"] == {"displayName": "Ada", "isLibrarian": True}
    assert member.json()["details"] == {"displayName": "Bob", "isLibrarian": False}
