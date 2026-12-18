# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

import pytest
from cratis_arc import Arc, ArcOptions, Role, RoleDeclaration, roles
from cratis_arc.authorization_manifest import authorization_manifest
from cratis_arc.role import declaration_of, role_name
from starlette.testclient import TestClient

from .fixtures.workspace.roles import Maintainer, Reader


def arc() -> Arc:
    return Arc("Workspace", packages=["tests.fixtures.workspace"], options=ArcOptions(environment="Development"))


def test_a_role_is_named_after_its_type_unless_it_pins_a_name() -> None:
    assert role_name(Reader) == "Reader"
    assert role_name(Maintainer) == "workspace-maintainer"
    assert role_name("Auditor") == "Auditor"


def test_a_role_type_declares_what_it_says() -> None:
    assert declaration_of(Maintainer) == RoleDeclaration(
        "workspace-maintainer",
        "Runs the workspace.",
        ("Reader", "cratis-identity:access-administrator"),
        True,
    )


def test_roles_accepts_types_and_names_alike() -> None:
    @roles(Reader, "Auditor")
    class Target:
        pass

    assert Target.__arc_authorization__.roles == ("Reader", "Auditor")


def test_the_manifest_holds_declared_and_referenced_roles_in_order() -> None:
    manifest = authorization_manifest(arc())

    assert [r["name"] for r in manifest["roles"]] == ["Auditor", "Reader", "Staff", "workspace-maintainer"]
    maintainer = manifest["roles"][3]
    assert maintainer == {
        "name": "workspace-maintainer",
        "description": "Runs the workspace.",
        "carries": ["Reader", "cratis-identity:access-administrator"],
        "operatorOnly": True,
        "systemOwner": False,
    }
    assert manifest["roles"][0]["description"] == ""


def test_a_system_owner_role_says_so_and_no_other_role_does() -> None:
    application = arc().declare_role("Support", "Helps customers", system_owner=True)

    owners = {r["name"]: r["systemOwner"] for r in authorization_manifest(application)["roles"]}

    assert owners == {"Auditor": False, "Reader": False, "Staff": True, "Support": True, "workspace-maintainer": False}


def test_the_same_role_with_and_without_the_system_owner_marker_is_refused() -> None:
    application = arc().declare_role("Staff", "Runs the service.")

    with pytest.raises(ValueError):
        authorization_manifest(application)


def test_the_manifest_holds_what_every_operation_requires() -> None:
    manifest = authorization_manifest(arc())

    rename = next(o for o in manifest["operations"] if o["name"].endswith("RenameWorkspace"))
    assert rename["kind"] == "Command"
    assert rename["roles"] == ["Reader", "workspace-maintainer"]
    assert rename["allowsAnonymous"] is False


def test_a_role_declared_without_a_type_is_in_the_manifest() -> None:
    application = arc().declare_role("Support", "Helps customers", carries=[Reader], operator_only=True)

    manifest = authorization_manifest(application)

    support = next(r for r in manifest["roles"] if r["name"] == "Support")
    assert support["carries"] == ["Reader"]
    assert support["operatorOnly"] is True


@pytest.mark.parametrize(
    ("description", "carries"),
    [("Says something else", ()), ("Reads the workspace.", ("Auditor",))],
    ids=["description", "carried-roles"],
)
def test_conflicting_role_declarations_are_refused_at_startup(description: str, carries: tuple[str, ...]) -> None:
    application = arc().declare_role(Reader, description, carries=carries)

    with pytest.raises(ValueError, match="Reader"), TestClient(application.asgi()):
        pass


def test_identical_role_declarations_are_allowed_at_startup() -> None:
    application = arc().declare_role(Reader, "Reads the workspace.")

    with TestClient(application.asgi()) as client:
        response = client.get("/.cratis/authorization")

    assert response.status_code == 200
    assert [r["name"] for r in response.json()["roles"]].count("Reader") == 1


def test_a_role_cannot_carry_itself() -> None:
    application = arc().declare_role("Loop", carries=["Loop"])

    with pytest.raises(ValueError, match="carries itself"):
        authorization_manifest(application)


def test_the_manifest_is_served_at_the_discovery_route() -> None:
    client = TestClient(arc().asgi())

    response = client.get("/.cratis/authorization")

    assert response.status_code == 200
    assert [r["name"] for r in response.json()["roles"]] == ["Auditor", "Reader", "Staff", "workspace-maintainer"]


_POLICY_SECRET = "manifest-policy-secret-sentinel"


def can_rename_workspace(secret: str) -> bool:
    return bool(secret)


@dataclass
class WorkspacePolicy:
    secret: str

    def __call__(self) -> bool:
        return bool(self.secret)


class ForwardingPolicy:
    def __getattr__(self, name: str) -> str:
        return _POLICY_SECRET

    def __call__(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("policy", "expected_name"),
    [
        (partial(can_rename_workspace, _POLICY_SECRET), "can_rename_workspace"),
        (WorkspacePolicy(_POLICY_SECRET), "WorkspacePolicy"),
        (ForwardingPolicy(), "ForwardingPolicy"),
    ],
    ids=["partial", "callable-object", "attribute-forwarding-object"],
)
def test_the_manifest_names_policies_without_exposing_bound_values(
    policy: Callable[..., bool], expected_name: str
) -> None:
    application = arc().authorize_namespace("Tests.Fixtures.Workspace", policies=[policy])
    with TestClient(application.asgi()) as client:
        response = client.get("/.cratis/authorization")

    assert response.status_code == 200
    assert _POLICY_SECRET not in response.text
    rename = next(o for o in response.json()["operations"] if o["name"].endswith("RenameWorkspace"))
    assert rename["policies"] == [expected_name]


class _NotAPackageRole(Role):
    """Declared outside the packages of the application."""


def test_a_role_outside_the_packages_of_the_application_is_not_in_its_manifest() -> None:
    names = [r["name"] for r in authorization_manifest(arc())["roles"]]

    assert "_NotAPackageRole" not in names
