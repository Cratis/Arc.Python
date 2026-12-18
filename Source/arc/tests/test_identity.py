# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from http.cookies import SimpleCookie

import pytest
from cratis_arc import Arc, AuthenticationRequest, AuthenticationResult, IdentityDetails, Principal, command, query
from pydantic import BaseModel
from starlette.testclient import TestClient


class AuthenticatedCaller:
    def __init__(self, roles: tuple[str, ...]) -> None:
        self.principal = Principal(id="ada", name="Ada", roles=roles, is_authenticated=True)

    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult:
        return AuthenticationResult.authenticated(self.principal)


def identity_app(roles: tuple[str, ...]) -> Arc:
    return Arc(packages=[__name__]).add_authentication_handler(AuthenticatedCaller(roles))


@command(route="/api/identity-test/command", roles=["B"])
class ChangeProtectedValue(BaseModel):
    def handle(self) -> None:
        pass


@query(route="/api/identity-test/query", roles=["B"])
def protected_value() -> list[str]:
    return ["visible"]


@pytest.mark.parametrize(
    ("principal_roles", "provider_roles", "expected"),
    [
        pytest.param(("Z", "a", "", "Z"), ["a", "A", "B", " \t"], ["A", "B", "Z", "a"], id="shared-example"),
        pytest.param(
            ("\ue000", " role ", "\x85", "\x1c"),
            ["\U00010000", "\u2000", "role", " \t"],
            ["\x1c", " role ", "role", "\U00010000", "\ue000"],
            id="unicode-ordinal-and-whitespace",
        ),
    ],
)
def test_me_merges_and_normalizes_roles(
    principal_roles: tuple[str, ...], provider_roles: list[str], expected: list[str]
) -> None:
    arc = identity_app(principal_roles).set_identity_provider(lambda: IdentityDetails(roles=provider_roles))

    response = TestClient(arc.asgi()).get("/.cratis/me")

    assert response.status_code == 200
    assert response.json()["roles"] == expected


@pytest.mark.parametrize(
    ("value", "status"),
    [
        pytest.param({"department": "Engineering"}, 200, id="plain-details"),
        pytest.param(IdentityDetails({"department": "Engineering"}, True), 200, id="details-without-roles"),
        pytest.param(IdentityDetails(is_user_authorized=False, roles=["B"]), 403, id="provider-denial"),
    ],
)
def test_me_preserves_provider_returns_and_expires_the_legacy_cookie(
    value: dict[str, str] | IdentityDetails, status: int
) -> None:
    arc = identity_app(("Z", "", "A", "Z")).set_identity_provider(lambda: value)

    response = TestClient(arc.asgi()).get("/.cratis/me", headers={"Cookie": ".cratis-identity=legacy"})

    assert response.status_code == status
    if status == 200:
        body = response.json()
        assert body["details"] == {"department": "Engineering"}
        assert body["roles"] == ["A", "Z"]
    else:
        assert response.content == b""
    cookie = SimpleCookie(response.headers["set-cookie"])[".cratis-identity"]
    assert cookie["max-age"] == "0"
    assert cookie["path"] == "/"


@pytest.mark.parametrize(
    ("method", "route"), [("POST", "/api/identity-test/command"), ("GET", "/api/identity-test/query")]
)
def test_details_only_role_does_not_authorize(method: str, route: str) -> None:
    def provide() -> IdentityDetails:
        return IdentityDetails(roles=["B"])

    client = TestClient(identity_app(("Z",)).set_identity_provider(provide).asgi())
    assert client.get("/.cratis/me").json()["roles"] == ["B", "Z"]
    assert client.request(method, route, json={}).status_code == 403

    caller_with_role = TestClient(identity_app(("Z", "B")).set_identity_provider(provide).asgi())
    assert caller_with_role.request(method, route, json={}).status_code == 200
