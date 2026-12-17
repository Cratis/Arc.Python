"""Fixture: roles declared as types, and the commands that require them."""

from __future__ import annotations

from cratis_arc import Role, SystemOwnerRole, command, roles
from pydantic import BaseModel


class Reader(Role):
    """Reads the workspace."""


class Maintainer(Role):
    """Runs the workspace.

    Holds it for the owners.
    """

    name = "workspace-maintainer"
    carries = (Reader, "cratis-identity:access-administrator")
    operator_only = True


class Staff(SystemOwnerRole):
    """Runs the service."""


@command
@roles(Maintainer, Reader)
class RenameWorkspace(BaseModel):
    name: str

    def handle(self) -> None:
        return None


@command
@roles("Auditor")
class AuditWorkspace(BaseModel):
    def handle(self) -> None:
        return None
