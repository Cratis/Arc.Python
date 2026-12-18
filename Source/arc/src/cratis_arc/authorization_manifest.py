# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The authorization manifest: what ``GET /.cratis/authorization`` answers, the same shape as Arc on .NET.

It holds the declared roles, ordered by name, and the roles, policies and scopes of every command and query. A role that
an operation names without a declaration is in it with an empty description.
"""

from __future__ import annotations

from functools import partial
from types import BuiltinFunctionType, FunctionType, MethodType
from typing import TYPE_CHECKING, Any

from .role import RoleDeclaration, declaration_of, registered_roles

if TYPE_CHECKING:
    from .application import Arc
    from .artifacts import AuthorizationOptions, Policy

__all__ = ["authorization_manifest", "roles_of"]

COMMAND_KIND = "Command"
QUERY_KIND = "Query"


def roles_of(arc: Arc) -> list[RoleDeclaration]:
    """The roles the application declares: role types of its packages and ``Arc.declare_role``, ordered by name.

    Declaring a role twice with different content is a mistake and raises.
    """
    arc.build()

    def included(role: type) -> bool:
        module = getattr(role, "__module__", "") or ""
        return not arc.packages or any(module == p or module.startswith(p + ".") for p in arc.packages)

    declared: dict[str, RoleDeclaration] = {}
    for declaration in [*(declaration_of(r) for r in registered_roles() if included(r)), *arc.declared_roles]:
        normalized = _normalized(declaration)
        existing = declared.get(normalized.name)
        if existing is not None and existing != normalized:
            raise ValueError(
                f"The role '{normalized.name}' is declared more than once with different descriptions, "
                "carried roles or operator restriction."
            )
        declared[normalized.name] = normalized
    return [declared[name] for name in sorted(declared)]


def authorization_manifest(arc: Arc) -> dict[str, Any]:
    """The manifest of ``arc``, as the wire has it: camelCase, in a fixed order."""
    arc.build()
    roles = {r.name: r for r in roles_of(arc)}
    operations = [
        *(_operation(arc, COMMAND_KIND, c.full_name, c.authorization) for c in arc.commands),
        *(_operation(arc, QUERY_KIND, q.fully_qualified_name, q.authorization) for q in arc.queries),
    ]
    for operation in operations:
        for name in operation["roles"]:
            roles.setdefault(name, RoleDeclaration(name))
    ordered = sorted(operations, key=lambda o: (o["kind"], o["name"]))
    return {"roles": [roles[name].as_wire() for name in sorted(roles)], "operations": ordered}


def _normalized(declaration: RoleDeclaration) -> RoleDeclaration:
    if not declaration.name.strip():
        raise ValueError("A declared role has a blank name.")
    if any(not c.strip() for c in declaration.carries):
        raise ValueError(f"The role '{declaration.name}' carries a role with a blank name.")
    carries = tuple(sorted(set(declaration.carries)))
    if declaration.name in carries:
        raise ValueError(f"The role '{declaration.name}' carries itself.")
    return RoleDeclaration(
        declaration.name, declaration.description, carries, declaration.operator_only, declaration.system_owner
    )


_NAMED = (FunctionType, MethodType, BuiltinFunctionType, type)


def _policy_name(policy: Policy) -> str:
    """Name a policy by its function or type, never by a value it holds (a partial's arguments, an object's fields)."""
    target: object = policy
    while isinstance(target, partial):
        target = target.func
    name = target.__name__ if isinstance(target, _NAMED) else None
    return name if isinstance(name, str) else type(target).__name__


def _operation(arc: Arc, kind: str, name: str, options: AuthorizationOptions) -> dict[str, Any]:
    applicable = [n for n in arc.authorization.namespaces if n.applies_to(name)]
    policies = [*options.policies, *(p for n in applicable for p in n.policies)]
    roles = [*options.roles, *(r for n in applicable for r in n.roles)]
    return {
        "kind": kind,
        "name": name,
        "roles": sorted({r for r in roles if r.strip()}),
        "policies": sorted({_policy_name(p) for p in policies}),
        "scopes": [],
        "allowsAnonymous": options.allow_anonymous and not applicable,
    }
