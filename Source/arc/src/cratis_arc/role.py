# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Roles declared as types: a role is a class that derives from :class:`Role`.

The name of the class is the name of the role, and its docstring is its description, as the name and the docstring of
an audience are in availability::

    class Reader(Role):
        '''Reads the workspace.'''


    class Maintainer(Role):
        '''Runs the workspace.'''

        carries = (Reader, "cratis-identity:access-administrator")


    @roles(Maintainer)
    @command
    class RenameWorkspace(BaseModel): ...

The role is in the authorization manifest and at ``GET /.cratis/authorization``, whether or not an operation requires
it. Strings keep working everywhere a role is named: ``@roles("Maintainer")`` and ``Arc.declare_role`` mean the same.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, ClassVar

__all__ = ["Role", "RoleDeclaration", "declaration_of", "registered_roles", "role_name"]


@dataclass(frozen=True)
class RoleDeclaration:
    """What the application says about a role, as the authorization manifest holds it."""

    name: str
    description: str = ""
    carries: tuple[str, ...] = ()
    operator_only: bool = False

    def as_wire(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "carries": list(self.carries),
            "operatorOnly": self.operator_only,
        }


_ROLES: list[type[Role]] = []


class Role:
    """Derive from this class to declare a role as a type.

    Set ``name`` when the role must be called something else than the class, such as a claim that already exists,
    ``description`` when the docstring is not it, ``carries`` to the roles a holder also holds (role types, or names
    for roles that are not types of this application) and ``operator_only`` when only the operator may assign it.
    """

    name: ClassVar[str | None] = None
    description: ClassVar[str | None] = None
    carries: ClassVar[tuple[type[Role] | str, ...]] = ()
    operator_only: ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls not in _ROLES:
            _ROLES.append(cls)


def registered_roles() -> list[type[Role]]:
    """Every role type declared so far."""
    return list(_ROLES)


def role_name(role: type[Role] | str) -> str:
    """The name of a role given as a role type or a name."""
    if isinstance(role, str):
        return role
    if isinstance(role, type) and issubclass(role, Role):
        pinned = role.__dict__.get("name")
        return pinned if isinstance(pinned, str) and pinned.strip() else role.__name__
    raise TypeError(f"A role is a Role type or a name, got {role!r}")


def declaration_of(role: type[Role]) -> RoleDeclaration:
    """What a role type declares."""
    description = role.__dict__.get("description")
    if not isinstance(description, str):
        doc = inspect.getdoc(role) if role.__dict__.get("__doc__") else ""
        description = " ".join((doc or "").split("\n\n")[0].split())
    carried = role.__dict__.get("carries", ())
    return RoleDeclaration(
        name=role_name(role),
        description=description,
        carries=tuple(role_name(c) for c in carried),
        operator_only=bool(role.__dict__.get("operator_only", False)),
    )
