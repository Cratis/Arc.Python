# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Authorization of commands and queries: anonymous, authenticated, roles, policies and namespace filters."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .artifacts import AuthorizationOptions

if TYPE_CHECKING:
    from .context import ArcContext

__all__ = ["AuthorizationDecision", "NamespaceAuthorization", "authorize_operation", "evaluate_policy"]


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason: str = ""


ALLOWED = AuthorizationDecision(True)


@dataclass
class NamespaceAuthorization:
    """A cross-cutting rule over every command and query below a namespace (``"Library.Admin"``)."""

    namespace: str
    roles: tuple[str, ...] = ()
    policies: tuple[Callable[..., Any], ...] = ()
    authenticated: bool = True

    def applies_to(self, full_name: str) -> bool:
        return full_name == self.namespace or full_name.startswith(self.namespace + ".")

    def as_options(self) -> AuthorizationOptions:
        return AuthorizationOptions(roles=self.roles, policies=self.policies, authenticated=self.authenticated)


@dataclass
class AuthorizationSettings:
    require_authentication_by_default: bool = False
    namespaces: list[NamespaceAuthorization] = field(default_factory=list)
    policies: dict[str, Callable[..., Any]] = field(default_factory=dict)
    """Policies by name, for what refers to a policy by name, such as a rehearsal's ``authorize``."""


async def evaluate_policy(policy: Callable[..., Any], context: ArcContext, target: Any) -> AuthorizationDecision:
    """Evaluate one policy for ``context``; ``target`` is offered to a parameter annotated with its type."""
    return await _evaluate_policy(policy, context, target)


async def _evaluate_policy(policy: Callable[..., Any], context: ArcContext, target: Any) -> AuthorizationDecision:
    from .services import invoke

    result = await invoke(policy, context, by_type={type(target): target} if target is not None else None)
    if inspect.isawaitable(result):  # pragma: no cover - invoke awaits
        result = await result
    if result is None or result is True:
        return ALLOWED
    if result is False:
        return AuthorizationDecision(False, "")
    if isinstance(result, str):
        return AuthorizationDecision(False, result)
    if isinstance(result, AuthorizationDecision):
        return result
    return AuthorizationDecision(bool(result))


async def authorize_operation(
    context: ArcContext,
    options: AuthorizationOptions,
    full_name: str,
    settings: AuthorizationSettings,
    target: Any = None,
) -> AuthorizationDecision:
    """Decide whether the caller may run an operation with these options."""
    principal = context.principal
    applicable = [n.as_options() for n in settings.namespaces if n.applies_to(full_name)]

    requirements: Sequence[AuthorizationOptions] = [options, *applicable]
    if options.allow_anonymous and not applicable:
        return ALLOWED

    needs_authentication = (settings.require_authentication_by_default and not options.allow_anonymous) or any(
        r.authenticated or r.roles or r.policies for r in requirements
    )
    if needs_authentication and not principal.is_authenticated:
        return AuthorizationDecision(False, "The caller is not authenticated")

    for requirement in requirements:
        if requirement.roles and not any(principal.is_in_role(role) for role in requirement.roles):
            return AuthorizationDecision(False, "The caller does not have a required role")
        for policy in requirement.policies:
            decision = await _evaluate_policy(policy, context, target)
            if not decision.allowed:
                return decision
    return ALLOWED
