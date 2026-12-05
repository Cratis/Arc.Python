# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity details of a signed-in user."""

from cratis_arc.testing import user
from starlette.testclient import TestClient

from main import create_app


def test_me_answers_the_details_of_the_caller() -> None:
    principal = user("ada", "Ada Lovelace")
    client = TestClient(create_app().asgi())
    headers = {"x-ms-client-principal-id": principal.id, "x-ms-client-principal-name": principal.name}

    response = client.get("/.cratis/me", headers={**headers, "x-cratis-tenant-id": "acme"})

    assert response.status_code == 200
    assert response.json()["details"] == {"displayName": "Ada Lovelace", "tenant": "acme"}
