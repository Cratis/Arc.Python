# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The Arc application: options, discovery, extensions and the registry of descriptors."""

from __future__ import annotations

import importlib
import logging
import os
import pkgutil
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar

from .artifacts import AuthorizationOptions, registered_commands, registered_queries, registered_read_models
from .auditing import Audit, LoggingAudit
from .authentication import AuthenticationHandler, ClaimsTransformation, ForwardedIdentityHandler, RolesProvider
from .authorization import AuthorizationDecision, AuthorizationSettings, NamespaceAuthorization, authorize_operation
from .caller_identity import check_caller_identity_names
from .context import ArcContext, Principal, QueryContext
from .descriptors import (
    CommandDescriptor,
    QueryDescriptor,
    ReadModelDescriptor,
    RouteOptions,
    describe_command,
    describe_query,
    describe_read_model,
)
from .forwarded_identity import ForwardedIdentityOptions, SignedForwardedIdentityHandler
from .forwarded_identity_hop import ForwardedIdentityClientCertificateOptions, validate_client_certificate_options
from .forwarded_identity_v2 import (
    ForwardedIdentityV2Options,
    InvalidForwardedIdentityV2Configuration,
    SignedForwardedIdentityV2Handler,
)
from .identity import (
    DevelopmentHeader,
    DevelopmentTenant,
    DevelopmentUser,
    IdentitySettings,
    TenantsProvider,
    UsersProvider,
    _ProviderRegistration,
    registered_identity_providers,
)
from .naming import DisplayStyle
from .on_behalf import OnBehalfOfOptions, OnBehalfOfSigningKeys
from .pipeline import AvailabilityGate, CommandFilter, CommandPipeline, GateOutcome, QueryFilter, QueryPipeline
from .query_health import QueryHealthOptions
from .rehearsals.configuration import PerRehearsal, RehearsalConfiguration, bind_options
from .rehearsals.model import Rehearsal, RehearsalContext, RehearsalOverrides, Rehearsals, RehearsalTrust
from .rehearsals.switching import (
    GatesSwitchingPolicy,
    SwitchingOptions,
    SwitchingPolicy,
    validate_switching_options,
)
from .responses import ResponseValueHandler
from .role import Role, RoleDeclaration, role_name
from .services import Services
from .tenancy import TenancyOptions

if TYPE_CHECKING:
    from starlette.applications import Starlette

__all__ = ["Arc", "ArcExtension", "ArcOptions"]

logger = logging.getLogger("cratis_arc")

Environment = Literal["Development", "Production"]

T = TypeVar("T")


def _environment_from_variables() -> str:
    for variable in ("CRATIS_ENVIRONMENT", "ARC_ENVIRONMENT"):
        value = os.environ.get(variable)
        if value:
            return value
    return "Production"


@dataclass
class ArcOptions:
    """Configuration of an Arc application.

    Args:
        route_prefix: Prefix of conventional routes (``api``).
        segments_to_skip: Leading namespace segments left out of routes, proxy folders and the structure (``1``,
            the top-level package).
        environment: ``Development`` turns on exception detail, anonymous discovery routes, the event model explorer,
            and rehearsals and availability overrides as sent in headers. Defaults to the first non-empty value of
            ``CRATIS_ENVIRONMENT`` and ``ARC_ENVIRONMENT``, in that order, or ``Production`` if both are unset or empty.
        introspection: ``"anonymous"``, ``"authenticated"``, or ``False`` to remove the discovery routes.
            ``None`` serves them anonymously in Development and to authenticated callers elsewhere.
        trust_forwarded_identity_headers: Authenticate from unsigned ``x-ms-client-principal`` headers (Azure, Lens).
            Only behind ingress that strips them from clients. ``None`` trusts them in Development only.
        forwarded_identity: Verify the identity AuthProxy forwards and signs (:class:`ForwardedIdentityOptions`).
            Behind AuthProxy a request runs in a rehearsal only under its ``v3`` proof.
        forwarded_identity_v2: Verify AuthProxy's ES256 signed forwarded identity v2 instead
            (:class:`~cratis_arc.forwarded_identity_v2.ForwardedIdentityV2Options`); v2 only, so not together with
            ``forwarded_identity``. It requires ``forwarded_identity_client_certificate``.
        forwarded_identity_client_certificate: Read forwarded identity only from a connection whose immediate peer
            presents AuthProxy's client certificate
            (:class:`~cratis_arc.forwarded_identity_hop.ForwardedIdentityClientCertificateOptions`).
        on_behalf_of: Verify the on-behalf sessions AuthProxy forwards for a support person or an agent
            (:class:`~cratis_arc.on_behalf.OnBehalfOfOptions`). Without it, a request carrying
            ``x-cratis-on-behalf-*`` headers fails authentication.
        correlation_header: The correlation header name.
        query_http_method: ``True`` registers the RFC ``QUERY`` method beside ``GET`` on query routes.
        display_names: How declared ids are shown by the structure and the event model.
        event_model: Serve the event model explorer at ``/.cratis/event-model``. ``None`` serves it in Development.
        metadata_directory: Where ``cratis-arc build`` embeds metadata such as the event model; defaults to ``.cratis``
            in the application's first package.
        event_model_strict: Make the event model's warnings (missing commands, events, read models) build errors.
        observable_keep_alive_ms: Keep-alive interval of the observable query hubs; ``0`` turns keep-alive off.
        query_health: Who may read ``/.cratis/queries/health``.
        switching: What callers may switch: rehearsals, tenants and availability overrides. Everything is off by
            default.
    """

    route_prefix: str = "api"
    segments_to_skip: int = 1
    environment: str = field(default_factory=_environment_from_variables)
    introspection: Literal["anonymous", "authenticated", False] | None = None
    trust_forwarded_identity_headers: bool | None = None
    forwarded_identity: ForwardedIdentityOptions | None = None
    forwarded_identity_v2: ForwardedIdentityV2Options | None = None
    forwarded_identity_client_certificate: ForwardedIdentityClientCertificateOptions | None = None
    on_behalf_of: OnBehalfOfOptions | None = None
    correlation_header: str = "X-Correlation-ID"
    query_http_method: bool = True
    display_names: DisplayStyle = "pascal_case"
    observable_keep_alive_ms: int = 25_000
    observable_wait_timeout_seconds: float = 30.0
    query_health: QueryHealthOptions = field(default_factory=QueryHealthOptions)
    tenancy: TenancyOptions = field(default_factory=TenancyOptions)
    require_authentication_by_default: bool = False
    event_model: bool | None = None
    metadata_directory: str | None = None
    event_model_strict: bool = False
    switching: SwitchingOptions = field(default_factory=SwitchingOptions)

    @property
    def is_development(self) -> bool:
        return self.environment.lower() == "development"

    @property
    def introspection_mode(self) -> Literal["anonymous", "authenticated", False]:
        if self.introspection is None:
            return "anonymous" if self.is_development else "authenticated"
        return self.introspection

    @property
    def trusts_forwarded_identity(self) -> bool:
        if self.trust_forwarded_identity_headers is None:
            return self.is_development
        return self.trust_forwarded_identity_headers

    @property
    def routes(self) -> RouteOptions:
        return RouteOptions(self.route_prefix, self.segments_to_skip)


class ArcExtension(Protocol):
    """An integration (MongoDB, Chronicle, availability...) that configures the application."""

    def configure(self, arc: Arc) -> None: ...


class Arc:
    """An Arc application.

    >>> arc = Arc("Library", packages=["library"])
    >>> app = arc.asgi()  # doctest: +SKIP

    Args:
        name: The application name, shown by the structure and the event model.
        packages: Packages (dotted names) whose commands, read models and queries the application serves. Every
            module below them is imported. Leave empty to serve everything decorated so far.
        options: :class:`ArcOptions`.
    """

    def __init__(
        self,
        name: str = "Arc",
        *,
        packages: Sequence[str] = (),
        options: ArcOptions | None = None,
        extensions: Sequence[ArcExtension] = (),
    ) -> None:
        self.name = name
        self.packages = list(packages)
        self.options = options or ArcOptions()
        self.services = Services()
        self.authentication_handlers: list[AuthenticationHandler] = []
        self.claims_transformations: list[ClaimsTransformation] = []
        self.roles_providers: list[RolesProvider] = []
        self.declared_roles: list[RoleDeclaration] = []
        self.authorization = AuthorizationSettings(
            require_authentication_by_default=self.options.require_authentication_by_default
        )
        self.response_handlers: list[ResponseValueHandler] = []
        self.command_filters: list[CommandFilter] = []
        self.query_filters: list[QueryFilter] = []
        self.availability_gates: list[AvailabilityGate] = []
        self.identity = IdentitySettings()
        self.identity_provider: _ProviderRegistration | None = None
        self.commands: list[CommandDescriptor] = []
        self.read_models: list[ReadModelDescriptor] = []
        self.queries: list[QueryDescriptor] = []
        self.features: dict[str, Any] = {}
        self.startup: list[Callable[[], Any]] = []
        self.shutdown: list[Callable[[], Any]] = []
        self.extensions: list[ArcExtension] = []
        self.http_routes: list[Any] = []
        self.websocket_routes: list[Any] = []
        self.built_in_read_models: list[tuple[type, tuple[Any, ...]]] = []
        self.rehearsals = Rehearsals()
        self.audit: Audit = LoggingAudit()
        self.configuration = RehearsalConfiguration()
        self.per_rehearsal_services: dict[Any, PerRehearsal[Any]] = {}
        self._switching_policy: SwitchingPolicy | None = None
        self._built = False
        from .event_model.hosting import install as install_event_model

        install_event_model(self)
        self.command_pipeline = CommandPipeline(self)
        self.query_pipeline = QueryPipeline(self)
        for extension in extensions:
            self.use(extension)

    # -- configuration ------------------------------------------------------------------------------------------

    def use(self, extension: ArcExtension) -> Arc:
        """Add an integration."""
        self.extensions.append(extension)
        extension.configure(self)
        return self

    def add_authentication_handler(self, handler: AuthenticationHandler) -> Arc:
        self.authentication_handlers.append(handler)
        return self

    def add_claims_transformation(self, transformation: ClaimsTransformation) -> Arc:
        """Enrich the authenticated principal, whichever handler authenticated it. Runs in registration order."""
        self.claims_transformations.append(transformation)
        return self

    def add_roles_provider(self, provider: RolesProvider) -> Arc:
        """Add roles from the application's own source to the principal's, after the claims transformations."""
        self.roles_providers.append(provider)
        return self

    def add_response_handler(self, handler: ResponseValueHandler) -> Arc:
        self.response_handlers.append(handler)
        return self

    def add_command_filter(self, command_filter: CommandFilter) -> Arc:
        self.command_filters.append(command_filter)
        return self

    def add_query_filter(self, query_filter: QueryFilter) -> Arc:
        self.query_filters.append(query_filter)
        return self

    def add_availability_gate(self, gate: AvailabilityGate) -> Arc:
        self.availability_gates.append(gate)
        return self

    def declare_role(
        self,
        name: str | type[Role],
        description: str = "",
        *,
        carries: Sequence[str | type[Role]] = (),
        operator_only: bool = False,
        system_owner: bool = False,
    ) -> Arc:
        """Declare a role the application uses, for the authorization manifest, without a :class:`Role` type.

        Declaring a role grants it to nobody and changes no check. Declaring it again with different content is refused
        when the ASGI host is created or the manifest is built.
        """
        self.declared_roles.append(
            RoleDeclaration(
                role_name(name), description, tuple(role_name(c) for c in carries), operator_only, system_owner
            )
        )
        return self

    def authorize_namespace(
        self,
        namespace: str,
        *,
        roles: Sequence[str] = (),
        policies: Sequence[Callable[..., Any]] = (),
    ) -> Arc:
        """Authorize every command and query below ``namespace`` (``"Library.Admin"``) in one place."""
        self.authorization.namespaces.append(
            NamespaceAuthorization(namespace=namespace, roles=tuple(roles), policies=tuple(policies))
        )
        return self

    def development_users(self, provider: UsersProvider | Sequence[DevelopmentUser]) -> Arc:
        """Users ``/.cratis/users`` lists for Lens: a sequence, or a function returning one."""
        self.identity.users.append(provider if callable(provider) else (lambda: list(provider)))
        return self

    def development_tenants(self, provider: TenantsProvider | Sequence[DevelopmentTenant]) -> Arc:
        """Tenants ``/.cratis/tenants`` lists for Lens."""
        self.identity.tenants.append(provider if callable(provider) else (lambda: list(provider)))
        return self

    def development_header(self, name: str, value: str = "", description: str = "") -> Arc:
        """A header ``/.cratis/context`` asks Lens to send with the selected user and tenant, such as
        ``arc.development_header("x-client-id", "{user.id}", "The subject the gateway authenticated")``."""
        self.identity.headers.append(DevelopmentHeader(name=name, value=value, description=description))
        return self

    def development_identity_headers(self, replace: bool = True) -> Arc:
        """Say that the development headers carry the identity, so Lens leaves out the Microsoft
        ``x-ms-client-principal*`` ones: for authentication that reads other headers."""
        self.identity.replace_identity_headers = replace
        return self

    def add_route(self, route: Any) -> Arc:
        """Add an :class:`~cratis_arc.hosting.routes.HttpRoute` or ``WebSocketRoute`` to the host."""
        from .hosting.routes import WebSocketRoute

        (self.websocket_routes if isinstance(route, WebSocketRoute) else self.http_routes).append(route)
        return self

    def add_read_model(self, read_model: type, *queries: Any) -> Arc:
        """Serve a read model an integration ships (``/.cratis/availability``), whatever ``packages`` says.

        ``read_model`` carries ``__arc_read_model__`` and ``queries`` are its ``QueryFunction`` objects; neither is in
        the global registry, so only applications that add them serve them. Call it before the host is built.
        """
        self.built_in_read_models.append((read_model, tuple(queries)))
        return self

    # -- rehearsals ---------------------------------------------------------------------------------------------

    def with_rehearsal(
        self,
        name: str,
        *,
        description: str = "",
        grants: Iterable[str] = (),
        suspends: Iterable[str] = (),
        available_for: str | Sequence[str] | None = None,
        available: Mapping[str, Any] | Sequence[Any] | None = None,
        authorize: str | Callable[..., Any] | None = None,
        overrides: RehearsalOverrides | None = None,
        allow_merge: bool = False,
    ) -> Arc:
        """Declare a rehearsal: a stage inside the production deployment a caller may select per request::

            arc.with_rehearsal(
                "Staging",
                available_for="Rehearsers",
                authorize="RehearsalUsers",
                overrides=RehearsalOverrides.allow("narrow", available_for="Testers", authorize="RehearsalUsers"),
                grants=["Preview"],
                suspends=["Payments/Settlement"],
            )

        Outside Development a caller may select it when the application allows rehearsal switching, the rehearsal
        is available to the caller and the caller satisfies its policy. With neither ``available_for``/``available``
        nor ``authorize``, nobody may select it outside Development.

        Args:
            name: A letter, then up to 31 letters, digits or dashes; unique without regard to case; not
                ``Production`` or ``Main``.
            description: What the rehearsal is for, shown by tooling.
            grants: Audiences every caller holds while in the rehearsal.
            suspends: Module, feature or slice paths suspended in the rehearsal; never overridable.
            available_for: Audiences of which the caller must hold one to select it. The caller's audiences are
                evaluated as in production, so neither ``grants`` nor rehearsal-level grants count.
            available: Further availability gates, every one of which must hold: expressions such as
                ``gate_of(not_="Suspended", when=...)`` from :mod:`cratis_arc.availability`.
            authorize: The policy the caller must satisfy: the name of a policy added with :meth:`add_policy`, or a
                policy ``(context) -> bool | str | None``.
            overrides: Who may override availability inside the rehearsal and how far:
                :meth:`RehearsalOverrides.allow`. Without it, nobody may outside Development.
            allow_merge: Let Chronicle merge the rehearsal into production. Off unless opted in.

        Raises:
            InvalidRehearsalName: The name is not valid or is reserved.
            DuplicateRehearsal: A rehearsal with the same name is declared.
        """
        self.rehearsals.add(
            Rehearsal.declare(
                name,
                description=description,
                grants=grants,
                suspends=suspends,
                available_for=available_for,
                available=available,
                authorize=authorize,
                overrides=overrides,
                allow_merge=allow_merge,
            )
        )
        return self

    def add_policy(self, name: str, policy: Callable[..., Any]) -> Arc:
        """Add an authorization policy by name, ``(context) -> bool | str | None``, for what refers to a policy by
        name, such as a rehearsal's ``authorize``."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("A policy needs a name")
        if not callable(policy):
            raise TypeError(f"A policy is callable, got {policy!r}")
        self.authorization.policies[name.strip()] = policy
        return self

    @property
    def switching_policy(self) -> SwitchingPolicy:
        """The switching policy: the one set with :meth:`use_switching_policy`, else the gates each rehearsal
        declares (:class:`~cratis_arc.rehearsals.GatesSwitchingPolicy`)."""
        return self._switching_policy or GatesSwitchingPolicy(self)

    def use_switching_policy(self, policy: SwitchingPolicy) -> Arc:
        """Decide who may select a rehearsal and how far a caller may override availability inside one. The
        application lock, ``options.switching.allow_rehearsal_switching``, is checked before the policy is asked."""
        self._switching_policy = policy
        return self

    def use_audit(self, audit: Audit) -> Arc:
        """Record audited actions with ``audit`` instead of the logging default."""
        self.audit = audit
        return self

    def use_configuration(self, configuration: RehearsalConfiguration | Mapping[str, Any]) -> Arc:
        """The configuration rehearsal-scoped options and services are created from, with rehearsal values at
        ``rehearsals:<Name>:<key>`` falling back to production's."""
        self.configuration = (
            configuration
            if isinstance(configuration, RehearsalConfiguration)
            else RehearsalConfiguration(configuration)
        )
        return self

    def add_per_rehearsal(
        self, service: type[T], section: str, factory: Callable[[dict[str, Any]], T]
    ) -> PerRehearsal[T]:
        """Keep one instance of ``service`` per rehearsal, created once by ``factory`` from ``section`` as that
        rehearsal sees it. A handler asking for ``service`` gets the instance of the rehearsal it runs in; one asking
        for ``PerRehearsal[service]`` gets every instance. Instances with ``close``/``aclose`` are closed on shutdown.
        """
        per_rehearsal = PerRehearsal(self, service, section, factory)
        if not self.per_rehearsal_services:
            self.startup.append(self._report_rehearsal_configuration)
            self.shutdown.append(self._close_per_rehearsal)
        self.per_rehearsal_services[service] = per_rehearsal
        return per_rehearsal

    def add_rehearsal_options(
        self,
        options_type: type[T],
        section: str,
        bind: Callable[[dict[str, Any]], T] | None = None,
    ) -> PerRehearsal[T]:
        """Bind ``section`` to ``options_type`` (a Pydantic model, a dataclass or a class taking keyword arguments)
        for production and every rehearsal. A handler asking for ``options_type`` gets the options of the rehearsal
        it runs in."""
        factory = bind or (lambda values: bind_options(options_type, values))
        return self.add_per_rehearsal(options_type, section, factory)

    def per_rehearsal(self, service: type[T]) -> PerRehearsal[T]:
        """The instances of a service registered with :meth:`add_per_rehearsal` or :meth:`add_rehearsal_options`."""
        return self.per_rehearsal_services[service]

    @contextmanager
    def enter_rehearsal(self, name: str | None) -> Iterator[RehearsalContext]:
        """Run the block in the rehearsal ``name`` (production for ``None``): work outside requests, such as a
        reactor handling an event of a rehearsal. Raises ``KeyError`` for a rehearsal that is not declared."""
        from .rehearsals.resolution import enter

        with enter(self._rehearsal_context(name, RehearsalTrust.SCOPE)) as context:
            yield context

    def _rehearsal_context(self, name: str | None, trust: RehearsalTrust) -> RehearsalContext:
        if name is None:
            return RehearsalContext()
        rehearsal = self.rehearsals.get(name)
        if rehearsal is None:
            raise KeyError(f"No rehearsal '{name}' is declared")
        return RehearsalContext(rehearsal, trust=trust)

    def _report_rehearsal_configuration(self) -> None:
        for service, per_rehearsal in self.per_rehearsal_services.items():
            for name in per_rehearsal.missing():
                logger.info(
                    "%s has no '%s' configuration of its own in the rehearsal '%s' and uses production's",
                    getattr(service, "__qualname__", service),
                    per_rehearsal.section,
                    name,
                )

    async def _close_per_rehearsal(self) -> None:
        for per_rehearsal in self.per_rehearsal_services.values():
            await per_rehearsal.close()

    def on_startup(self, callback: Callable[[], Any]) -> Arc:
        self.startup.append(callback)
        return self

    def on_shutdown(self, callback: Callable[[], Any]) -> Arc:
        self.shutdown.append(callback)
        return self

    # -- discovery ----------------------------------------------------------------------------------------------

    def build(self) -> Arc:
        """Import the packages and describe every command, read model and query. Idempotent."""
        if self._built:
            return self
        for package in self.packages:
            _import_all(package)

        def included(target: Any) -> bool:
            module = getattr(target, "__module__", "") or ""
            if not self.packages:
                return True
            return any(module == p or module.startswith(p + ".") for p in self.packages)

        routes = self.options.routes
        commands = sorted(
            (describe_command(c, routes) for c in registered_commands() if included(c)), key=lambda d: d.full_name
        )
        read_models = {r: describe_read_model(r) for r in registered_read_models() if included(r)}
        queries: list[QueryDescriptor] = []
        for function in registered_queries():
            target = function.owner or function.function
            if function.owner is not None and function.owner not in read_models:
                continue
            if not included(target):
                continue
            queries.append(describe_query(function, read_models, routes))
        for read_model, functions in self.built_in_read_models:
            read_models[read_model] = describe_read_model(read_model)
            queries.extend(describe_query(f, read_models, routes) for f in functions)
        queries.sort(key=lambda q: q.fully_qualified_name)
        discovered_read_models = sorted(read_models.values(), key=lambda r: r.full_name)
        for described in queries:
            check_caller_identity_names(described, self.options.tenancy.query_parameter)

        identity_provider = self.identity_provider
        if identity_provider is None:
            providers = [p for p in registered_identity_providers() if included(p.function)]
            if len(providers) > 1:
                names = ", ".join(p.function.__qualname__ for p in providers)
                raise RuntimeError(f"Only one identity details provider may exist, found: {names}")
            identity_provider = providers[0] if providers else None

        handlers = self._prepare_authentication_handlers()
        _check_routes(commands, queries)
        development = self.options.is_development
        # Last validation, so a build that fails and is retried warns about deprecated settings once.
        validate_switching_options(self.options.switching)

        # The handler list may be caller-supplied, so write it before anything else is published.
        self.authentication_handlers[:] = handlers
        self.commands = commands
        self.queries = queries
        self.read_models = discovered_read_models
        self.identity_provider = identity_provider
        self._built = True
        if development:
            logger.warning(
                "Arc Development mode is enabled: by default, Arc accepts rehearsal selection and availability "
                "overrides from request headers, trusts unsigned forwarded identity headers, allows anonymous access "
                "to discovery and query health, and includes exception details in responses."
            )
        return self

    def _prepare_authentication_handlers(self) -> list[AuthenticationHandler]:
        handlers = self.authentication_handlers.copy()
        forwarded = self.options.forwarded_identity
        on_behalf_of = self.options.on_behalf_of
        tenancy = self.options.tenancy
        tenant_header = tenancy.header if tenancy.resolver == "header" else None
        if on_behalf_of is not None and on_behalf_of.enabled:
            problem = OnBehalfOfSigningKeys.of(on_behalf_of).problem
            if problem is not None:
                logger.error("On-behalf forwarding is misconfigured and refuses every forward: %s", problem)
        client_certificate = self.options.forwarded_identity_client_certificate
        validate_client_certificate_options(client_certificate)
        if client_certificate is not None and client_certificate.required:
            logger.warning(
                "Forwarded identity requires a transport client certificate. Serve the application from an ASGI server "
                "that requests client certificates and reports them through the ASGI TLS extension. Without a trusted "
                "transport certificate, forwarded identity is refused."
            )
        forwarded_v2 = self.options.forwarded_identity_v2
        if forwarded_v2 is not None:
            if forwarded is not None:
                raise InvalidForwardedIdentityV2Configuration(
                    "it is v2 only and refuses v1 and v3 envelopes: remove forwarded_identity"
                )
            if client_certificate is None or not client_certificate.required:
                raise InvalidForwardedIdentityV2Configuration(
                    "it requires the forwarding hop's client certificate: set forwarded_identity_client_certificate "
                    "with required=True"
                )
            if not any(isinstance(h, SignedForwardedIdentityV2Handler) for h in handlers):
                # First, so forwarded identity is authenticated by a v2 envelope or not at all.
                handlers.insert(
                    0,
                    SignedForwardedIdentityV2Handler(
                        forwarded_v2, tenant_header=tenant_header, client_certificate=client_certificate
                    ),
                )
        if forwarded is not None and not any(isinstance(h, SignedForwardedIdentityHandler) for h in handlers):
            # First, so a forwarded credential is authenticated by its signature or not at all.
            handlers.insert(
                0,
                SignedForwardedIdentityHandler(
                    forwarded,
                    tenant_header=tenant_header,
                    on_behalf_of=on_behalf_of,
                    client_certificate=client_certificate,
                ),
            )
        if self.options.trusts_forwarded_identity and not any(
            isinstance(h, ForwardedIdentityHandler) for h in handlers
        ):
            handlers.append(
                ForwardedIdentityHandler(
                    on_behalf_of, tenant_header=tenant_header, client_certificate=client_certificate
                )
            )
        return handlers

    def set_identity_provider(self, function: Callable[..., Any], details: Any = None) -> Arc:
        self.identity_provider = _ProviderRegistration(function, details)
        return self

    def command(self, name: str) -> CommandDescriptor:
        """The descriptor of a command by full name, class name or type."""
        self.build()
        for descriptor in self.commands:
            if name in (descriptor.full_name, descriptor.name):
                return descriptor
        raise KeyError(name)

    def command_for(self, command_type: type) -> CommandDescriptor:
        self.build()
        for descriptor in self.commands:
            if descriptor.type is command_type:
                return descriptor
        raise KeyError(command_type.__qualname__)

    def query(self, name: str) -> QueryDescriptor:
        """The descriptor of a query by fully qualified name."""
        self.build()
        for descriptor in self.queries:
            if name.lower() == descriptor.fully_qualified_name.lower():
                return descriptor
        raise KeyError(name)

    def query_for(self, function: Any) -> QueryDescriptor:
        self.build()
        raw = getattr(function, "function", function)
        for descriptor in self.queries:
            if descriptor.function is raw:
                return descriptor
        raise KeyError(getattr(raw, "__qualname__", str(raw)))

    # -- running ------------------------------------------------------------------------------------------------

    def context(
        self,
        *,
        principal: Principal | None = None,
        tenant_id: str | None = None,
        correlation_id: uuid.UUID | None = None,
        query: QueryContext | None = None,
        headers: dict[str, str] | None = None,
        rehearsal: str | RehearsalContext | None = None,
    ) -> ArcContext:
        """A context for running commands and queries in process (tests, jobs, background work).

        ``rehearsal`` runs it in a declared rehearsal, by name, or in a :class:`RehearsalContext` with overrides.
        """
        self.build()
        context = ArcContext(arc=self)
        if principal is not None:
            context.principal = principal
        if tenant_id is not None:
            context.tenant_id = tenant_id
        if correlation_id is not None:
            context.correlation_id = correlation_id
        if query is not None:
            context.query = query
        if headers is not None:
            context.headers = headers
        if isinstance(rehearsal, RehearsalContext):
            context.rehearsal = rehearsal
        elif rehearsal is not None:
            context.rehearsal = self._rehearsal_context(rehearsal, RehearsalTrust.SCOPE)
        return context

    async def execute(self, command: Any, context: ArcContext | None = None) -> Any:
        """Execute a command instance in process, through the whole pipeline. Returns the ``CommandResult``."""
        from .wire import encode

        descriptor = self.command_for(type(command))
        return await self.command_pipeline.execute(descriptor, encode(command), context or self.context())

    async def perform(self, query: Any, context: ArcContext | None = None, **arguments: Any) -> Any:
        """Perform a query (its function, or its fully qualified name) in process. Returns the ``QueryResult``."""
        descriptor = self.query(query) if isinstance(query, str) else self.query_for(query)
        from .wire import encode

        execution = await self.query_pipeline.perform(
            descriptor, {k: encode(v) for k, v in arguments.items()}, context or self.context()
        )
        return execution.result

    async def gate(
        self, context: ArcContext, descriptor: CommandDescriptor | QueryDescriptor, arguments: dict[str, Any]
    ) -> GateOutcome | None:
        for gate in self.availability_gates:
            outcome = await gate(context, descriptor, arguments)
            if outcome is not None:
                return outcome
        return None

    async def authorize(
        self, context: ArcContext, options: AuthorizationOptions, full_name: str, target: Any
    ) -> AuthorizationDecision:
        return await authorize_operation(context, options, full_name, self.authorization, target)

    def asgi(self) -> Starlette:
        """The ASGI application serving the Arc HTTP contract. Mount it, or run it with uvicorn."""
        from .hosting.asgi import create_app

        return create_app(self)


def _check_routes(commands: list[CommandDescriptor], queries: list[QueryDescriptor]) -> None:
    seen: dict[str, str] = {}
    for descriptor in commands:
        _claim(seen, descriptor.route, descriptor.full_name)
    for query in queries:
        _claim(seen, query.route, query.fully_qualified_name)


def _claim(seen: dict[str, str], route: str, owner: str) -> None:
    key = route.lower()
    if key in seen and seen[key] != owner:
        raise RuntimeError(f"'{owner}' and '{seen[key]}' resolve to the same route '{route}'")
    seen[key] = owner


def _import_all(package: str) -> None:
    module = importlib.import_module(package)
    path = getattr(module, "__path__", None)
    if path is None:
        return
    for info in pkgutil.walk_packages(path, prefix=package + "."):
        name = info.name
        if any(part.startswith("_") and part != "__init__" for part in name.split(".")[1:]):
            continue
        if name.split(".")[-1] in ("tests", "test", "conftest"):
            continue
        importlib.import_module(name)
