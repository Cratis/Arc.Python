# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Cratis Arc for Python: an opinionated CQRS framework on ASGI, compatible with the Arc HTTP contract."""

from importlib.metadata import PackageNotFoundError, version

from .application import Arc, ArcExtension, ArcOptions
from .artifacts import allow_anonymous, authorize, command, observable_query, query, read_model, roles
from .authentication import (
    AuthenticationHandler,
    AuthenticationRefused,
    AuthenticationRequest,
    AuthenticationResult,
    ClaimsTransformation,
    ForwardedIdentityHandler,
    RolesProvider,
)
from .caller_identity import CallerIdentity
from .concepts import concept, is_concept
from .context import DEFAULT_TENANT, ArcContext, Claim, Principal, QueryContext, current_context
from .identity import (
    DevelopmentHeader,
    DevelopmentTenant,
    DevelopmentUser,
    IdentityContext,
    IdentityDetails,
    identity_details_provider,
)
from .observable import NOT_READY, Observable, ObservableSubject, observe
from .pipeline import GateOutcome, PageableSource
from .responses import CommandContext, ResponseValueHandler, register_handled_type
from .results import (
    CommandResult,
    Paging,
    QueryResult,
    Result,
    Severity,
    SortDirection,
    Sorting,
    ValidationResult,
)
from .role import Role, RoleDeclaration, SystemOwnerRole
from .services import Services, UnresolvedDependencyError
from .tenancy import TenancyOptions, TenantRequest
from .validation import validator

try:
    __version__ = version("cratis-arc")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.0.0"

__all__ = [
    "DEFAULT_TENANT",
    "NOT_READY",
    "Arc",
    "ArcContext",
    "ArcExtension",
    "ArcOptions",
    "AuthenticationHandler",
    "AuthenticationRefused",
    "AuthenticationRequest",
    "AuthenticationResult",
    "ClaimsTransformation",
    "CallerIdentity",
    "Claim",
    "CommandContext",
    "CommandResult",
    "DevelopmentHeader",
    "DevelopmentTenant",
    "DevelopmentUser",
    "ForwardedIdentityHandler",
    "RolesProvider",
    "GateOutcome",
    "IdentityContext",
    "IdentityDetails",
    "Observable",
    "ObservableSubject",
    "PageableSource",
    "Paging",
    "Principal",
    "QueryContext",
    "QueryResult",
    "ResponseValueHandler",
    "Result",
    "Services",
    "Severity",
    "SortDirection",
    "Sorting",
    "TenancyOptions",
    "TenantRequest",
    "UnresolvedDependencyError",
    "ValidationResult",
    "__version__",
    "allow_anonymous",
    "authorize",
    "command",
    "concept",
    "current_context",
    "identity_details_provider",
    "is_concept",
    "observable_query",
    "observe",
    "query",
    "read_model",
    "register_handled_type",
    "Role",
    "SystemOwnerRole",
    "RoleDeclaration",
    "roles",
    "validator",
]
