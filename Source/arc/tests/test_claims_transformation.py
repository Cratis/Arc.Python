# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.
import base64
import json
import uuid
from collections.abc import Sequence
from dataclasses import replace

from cratis_arc import Arc, ArcOptions
from cratis_arc.authentication import (
    AuthenticationHandler,
    AuthenticationRefused,
    AuthenticationRequest,
    AuthenticationResult,
    RolesProvider,
    authenticate,
)
from cratis_arc.context import ANONYMOUS, Claim, Principal
from starlette.testclient import TestClient

from .fixtures.library.authors import registration

REQUEST = AuthenticationRequest(headers={}, cookies={}, query={}, path="/", method="GET")
ADA = Principal(id="ada", name="Ada", roles=("Viewer",), claims=(Claim("tenant", "north"),), is_authenticated=True)


class Credential:
    def __init__(self, principal: Principal = ADA) -> None:
        self.principal = principal

    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult:
        return AuthenticationResult.authenticated(self.principal)


class Nobody:
    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult:
        return AuthenticationResult.anonymous()


class AddsDepartment:
    async def transform(self, principal: Principal, request: AuthenticationRequest) -> Principal:
        return replace(principal, claims=(*principal.claims, Claim("department", "Engineering")))


class RoleFromDepartment:
    async def transform(self, principal: Principal, request: AuthenticationRequest) -> Principal:
        return replace(principal, roles=(*principal.roles, f"dept:{principal.claim('department')}"))


class CannotComplete:
    async def transform(self, principal: Principal, request: AuthenticationRequest) -> Principal:
        raise AuthenticationRefused("directory unavailable")


class DropsTheCaller:
    async def transform(self, principal: Principal, request: AuthenticationRequest) -> Principal:
        return ANONYMOUS


class Grants:
    def __init__(self, *roles: str) -> None:
        self.roles_granted = roles
        self.seen: list[tuple[str, ...]] = []

    async def roles(self, principal: Principal, request: AuthenticationRequest) -> Sequence[str]:
        self.seen.append(principal.roles)
        return self.roles_granted


class RolesUnavailable:
    async def roles(self, principal: Principal, request: AuthenticationRequest) -> Sequence[str]:
        raise AuthenticationRefused("access unavailable")


class RolesOfTheWrongKind:
    async def roles(self, principal: Principal, request: AuthenticationRequest) -> Sequence[str]:
        return [42]  # type: ignore[list-item]


class Counting:
    def __init__(self) -> None:
        self.calls = 0

    async def transform(self, principal: Principal, request: AuthenticationRequest) -> Principal:
        self.calls += 1
        return principal

    async def roles(self, principal: Principal, request: AuthenticationRequest) -> Sequence[str]:
        self.calls += 1
        return ()


async def test_a_transformation_enriches_the_principal_the_handler_built() -> None:
    result = await authenticate([Credential()], REQUEST, transformations=[AddsDepartment()])
    assert result.outcome == "authenticated"
    assert result.principal.claim("department") == "Engineering"
    assert result.principal.id == "ada"


async def test_transformations_run_in_order_each_seeing_the_one_before() -> None:
    result = await authenticate([Credential()], REQUEST, transformations=[AddsDepartment(), RoleFromDepartment()])
    assert result.principal.roles == ("Viewer", "dept:Engineering")


async def test_a_roles_provider_adds_roles_without_duplicates_and_removes_none() -> None:
    result = await authenticate([Credential()], REQUEST, roles_providers=[Grants("Editor", "Viewer")])
    assert result.principal.roles == ("Viewer", "Editor")
    assert result.principal.claim("tenant") == "north"


async def test_providers_run_after_the_transformations_each_seeing_the_ones_before() -> None:
    first, second = Grants("Editor"), Grants("Admin")
    result = await authenticate(
        [Credential()],
        REQUEST,
        transformations=[AddsDepartment(), RoleFromDepartment()],
        roles_providers=[first, second],
    )
    assert first.seen == [("Viewer", "dept:Engineering")]
    assert second.seen == [("Viewer", "dept:Engineering", "Editor")]
    assert result.principal.roles == ("Viewer", "dept:Engineering", "Editor", "Admin")


async def test_a_step_that_cannot_complete_the_principal_fails_the_request() -> None:
    reported: list[str] = []
    result = await authenticate([Credential()], REQUEST, transformations=[CannotComplete()], report=reported.append)
    assert result.outcome == "failed"
    assert reported == ["directory unavailable"]


async def test_unavailable_roles_fail_the_request_rather_than_continue_with_fewer() -> None:
    reported: list[str] = []
    result = await authenticate([Credential()], REQUEST, roles_providers=[RolesUnavailable()], report=reported.append)
    assert result.outcome == "failed"
    assert reported == ["access unavailable"]


async def test_a_principal_that_is_not_authenticated_fails_the_request() -> None:
    assert (await authenticate([Credential()], REQUEST, transformations=[DropsTheCaller()])).outcome == "failed"


async def test_roles_that_are_not_strings_fail_the_request() -> None:
    assert (await authenticate([Credential()], REQUEST, roles_providers=[RolesOfTheWrongKind()])).outcome == "failed"


async def test_nothing_runs_for_an_anonymous_caller() -> None:
    counting = Counting()
    handlers: list[AuthenticationHandler] = [Nobody()]
    result = await authenticate(handlers, REQUEST, transformations=[counting], roles_providers=[counting])
    assert result.outcome == "anonymous"
    assert counting.calls == 0


async def test_another_error_is_a_server_failure_not_a_refusal() -> None:
    class Boom:
        async def roles(self, principal: Principal, request: AuthenticationRequest) -> Sequence[str]:
            raise RuntimeError("boom")

    try:
        await authenticate([Credential()], REQUEST, roles_providers=[Boom()])
    except RuntimeError:
        return
    raise AssertionError("a RuntimeError must not be turned into a refusal")


def hosted(*, provider: RolesProvider | None = None) -> TestClient:
    registration.REGISTERED.clear()
    arc = Arc(
        "Library",
        packages=["tests.fixtures.library"],
        options=ArcOptions(environment="Development", segments_to_skip=3),
    )
    if provider is not None:
        arc.add_roles_provider(provider)
    return TestClient(arc.asgi())


def forwarded(roles: list[str]) -> dict[str, str]:
    payload = {"identityProvider": "aad", "userId": "u1", "userDetails": "Ada", "userRoles": roles, "claims": []}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


def test_a_hosted_command_is_authorized_by_a_role_the_provider_granted() -> None:
    command = {"id": str(uuid.uuid4())}
    path = "/api/authors/registration/remove-author"
    assert hosted().post(path, json=command, headers=forwarded(["Viewer"])).status_code == 403
    assert hosted(provider=Grants("Admin")).post(path, json=command, headers=forwarded(["Viewer"])).status_code == 200


def test_a_hosted_request_is_refused_as_unauthenticated_when_the_roles_are_unavailable() -> None:
    response = hosted(provider=RolesUnavailable()).post(
        "/api/authors/registration/remove-author", json={"id": str(uuid.uuid4())}, headers=forwarded(["Viewer"])
    )
    assert response.status_code == 401
