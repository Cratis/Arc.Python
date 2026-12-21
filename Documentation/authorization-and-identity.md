---
title: Authorization and identity
description: Authenticate callers, authorize commands and queries with roles and policies, serve /.cratis/me identity details and development users in Arc for Python.
---

Arc for Python decides who the caller is once per request, with a chain of authentication handlers, then authorizes every command and query, and every observable query subscription, against that caller. The identity the frontend sees at `/.cratis/me` comes from the same authenticated principal.

## Authentication

Authentication handlers run in order; the first that recognizes the request decides:

| Handler returns | Effect |
| --- | --- |
| `AuthenticationResult.authenticated(principal)` | The caller is `principal`; later handlers do not run |
| `AuthenticationResult.failed(reason)` | The request answers `401` with `{"message": "Authentication failed."}`; the reason is not sent |
| `AuthenticationResult.anonymous()` | Let the next handler try; with none left, the caller is anonymous |

Write a handler for your scheme, for example API keys for a service:

```python
from cratis_arc import AuthenticationRequest, AuthenticationResult, Principal


class ApiKeyHandler:
    def __init__(self, keys: dict[str, Principal]) -> None:
        self.keys = keys

    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult:
        key = request.headers.get("x-api-key")
        if key is None:
            return AuthenticationResult.anonymous()
        principal = self.keys.get(key)
        if principal is None:
            return AuthenticationResult.failed("Unknown API key")
        return AuthenticationResult.authenticated(principal)


arc.add_authentication_handler(
    ApiKeyHandler({"…": Principal(id="importer", name="Importer", roles=("Admin",), is_authenticated=True)})
)
```

`AuthenticationRequest` carries `headers` (lowercase names), `cookies`, `query`, `path` and `method`. Keep keys out of source control. A `Principal` has `id`, `name`, `roles`, `claims`, `is_authenticated` and `identity_provider`, with `is_in_role(role)`, `claim(type)` and `claims_of(type)`.

### Forwarded identity headers

`ForwardedIdentityHandler` reads the `x-ms-client-principal` headers that Azure Container Apps, Azure App Service and the Lens browser extension send: the base64 client principal document, and `x-ms-client-principal-id` and `-name`. Roles come from `userRoles` and the role claims.

These headers are unsigned, so anyone can send them. Arc trusts them only when `ArcOptions.trust_forwarded_identity_headers` is true, which is the default in Development only. Turn it on in production only behind ingress that strips the headers from client requests. When it is on, Arc adds the handler after yours.

### Signed forwarded identity

Cratis AuthProxy signs the identity it forwards. Configure its audience and keys, and Arc verifies the signature exactly as Arc on .NET does:

```python
import os

from cratis_arc import Arc, ArcOptions
from cratis_arc.forwarded_identity import ForwardedIdentityKey, ForwardedIdentityOptions

arc = Arc(
    "Harbor",
    options=ArcOptions(
        forwarded_identity=ForwardedIdentityOptions(
            audience="harbor",
            keys=[ForwardedIdentityKey("2026-01", secret_base64=os.environ["FORWARDED_IDENTITY_KEY"])],
        )
    ),
)
```

| Option | Rule |
| --- | --- |
| `audience` | The audience AuthProxy signs for the application: 1 to 128 printable ASCII characters |
| `keys` | 1 to 8 keys, several while keys rotate. A key id is 1 to 64 of `A-Z`, `a-z`, `0-9`, `_` and `-`; a secret is exactly 32 bytes, standard base64 encoded |

Invalid options raise `InvalidForwardedIdentityConfiguration` when the application is built.

AuthProxy sends `x-cratis-forwarded-identity-signature: v1.<keyId>.<timestamp>.<nonce>.<mac>`. The MAC is HMAC-SHA256 over the audience, the key id, the timestamp, the nonce, the method, the escaped path (without the query) and every covered header: the `x-ms-client-principal*` headers, the tenant header and the token headers. A `v3` envelope also covers `x-cratis-rehearsal`, `x-cratis-availability-overrides` and `x-cratis-availability-override-permission`. Only a `v3` proof lets a request run in a [rehearsal](rehearsals.md#confirming-a-selection-for-authproxy).

- The verifier runs first. A request without a forwarded credential is anonymous to it; one with a credential is authenticated by the signature or refused with `401`. There is no unsigned fallback.
- An envelope is fresh from 30 seconds ahead to 60 seconds old. Its nonce is accepted once per process.
- A covered header sent twice, a value with a control or non-ASCII character, or a principal that is not well formed or does not match `x-ms-client-principal-id` is refused.
- A forward on behalf of another caller (`x-cratis-on-behalf-*`) is accepted only when its signed assertion verifies too; see [Acting on behalf of a user](#acting-on-behalf-of-a-user). Any other `x-cratis-on-behalf-*` header is refused.
- Rejections are logged as a fixed reason code, never with a header value or a secret.

The published interoperability vectors of Arc on .NET verify. Run the verifier behind an ingress that is the only way in, and keep the keys out of source control.

### Require AuthProxy's client certificate

Arc can also check who opened the connection. With required client-certificate admission, forwarded identity is read only from a connection on which AuthProxy presented its client certificate. This covers unsigned headers, `v1` and `v3` envelopes, and on-behalf sessions. Signed forwarded identity v2 always requires it.

```python
from cratis_arc.forwarded_identity_hop import ForwardedIdentityClientCertificateOptions

arc = Arc(
    "Harbor",
    options=ArcOptions(
        forwarded_identity=ForwardedIdentityOptions(audience="harbor", keys=keys),
        forwarded_identity_client_certificate=ForwardedIdentityClientCertificateOptions(
            required=True,
            trusted_certificate_authorities_path="/certificates/authproxy-client-ca.pem",
            allowed_dns_names=["authproxy.internal"],
        ),
    ),
)
```

| Option | Rule |
| --- | --- |
| `required` | Read forwarded identity only from an admitted connection. Off by default |
| `trusted_certificate_authorities_path` | A PEM bundle of the certificate authorities that issue AuthProxy's client certificate, at most 1 MiB. Every certificate in it must be a certificate authority |
| `allowed_dns_names` | The DNS names the certificate may carry in its subject alternative names. Matched exactly, without regard to case. A wildcard name is not allowed |
| `reload_interval` | Seconds between reloads of the bundle; at least 5, default 60 |

A certificate is admitted when all of these hold:

- It chains to a certificate authority in the bundle, and only to those. System roots are never used.
- It is valid now.
- It may authenticate clients: it has no extended key usage, or `clientAuth` among them.
- One of its DNS subject alternative names is allowed. The common name is never used, and a wildcard name never matches.

The chain is validated against the RFC 5280 profile of the [`cryptography`](https://cryptography.io) package. That profile also asks the authority for a key usage and the certificate for an authority key identifier, as certificates issued by cert-manager or another CA tool have.

The checks need the optional `cryptography` dependency: install `cratis-arc[forwarded-identity]`.

Arc reads the certificate the ASGI server reports through the [ASGI TLS extension](https://asgi.readthedocs.io/en/latest/specs/tls.html), `scope["extensions"]["tls"]["client_cert_chain"]`, never a header. A header that forwards a certificate is not proof of the connection.

Serve the application from an ASGI server that terminates TLS itself, requests client certificates, and reports them through that extension. Uvicorn does not report them, so behind Uvicorn every forwarded identity is refused. Do not terminate TLS in front of the application: the terminator would become the peer. Restrict every other way in.

Admission is checked when the application is built:

- A missing path, no allowed names, a wildcard name, a reload interval under 5 seconds, or a bundle that cannot be read raises `InvalidForwardedIdentityClientCertificate`.
- A warning reminds you that the server must request client certificates.

At run time:

- The bundle is reread on the first check after each interval. Rotate by putting the old and new authorities in one bundle, then deploy the new client certificate, then remove the old authority.
- A missing, unreadable, empty, malformed or oversized replacement keeps the last good bundle. It logs a warning with the path and the SHA-256 of the replacement, never its contents.
- A request from a connection that is not admitted is anonymous to the unsigned, `v1` and `v3` handlers.
- A refused connection is logged as a warning at most once per reason per minute. The warning has the reason, the certificate's SHA-256 fingerprint and subject, and how many warnings were suppressed. It never has a header value.

### Signed forwarded identity v2

AuthProxy can sign what it forwards with ES256 instead: an ECDSA P-256 signature that Arc verifies with a public key, so the application holds no signing secret. Arc for Python verifies the v2 contract exactly as Arc on .NET does. The contract is described in [Signed forwarded identity v2](/arc/backend/csharp/asp-net-core/signed-forwarded-identity-v2/).

```python
from cratis_arc.forwarded_identity_v2 import (
    ForwardedIdentityPublicKey,
    ForwardedIdentityV2Options,
    ProcessLocalForwardedIdentityNonceStore,
)


class People:
    async def find(self, issuer: str, subject: str) -> str | None:
        return await people.person_of(issuer, subject)  # the application's persisted mapping, or None


arc = Arc(
    "Harbor",
    options=ArcOptions(
        forwarded_identity_v2=ForwardedIdentityV2Options(
            resource="https://api.harbor.example.com",
            audience="harbor-api",
            realm_issuer="https://identity.example.com",
            public_keys=[ForwardedIdentityPublicKey("2026-01", os.environ["AUTHPROXY_V2_PUBLIC_KEY_PEM"])],
            nonce_store=ProcessLocalForwardedIdentityNonceStore(),
            person_directory=People(),
        ),
        forwarded_identity_client_certificate=ForwardedIdentityClientCertificateOptions(
            required=True,
            trusted_certificate_authorities_path="/certificates/authproxy-client-ca.pem",
            allowed_dns_names=["authproxy.internal"],
        ),
    ),
)
```

| Option | Rule |
| --- | --- |
| `resource` | The application's resource indicator |
| `audience` | The catalog audience AuthProxy signs for: 1 to 64 of `a-z`, `0-9` and single `-` between them, starting with a letter. It is never the resource URL |
| `realm_issuer` | The trusted realm issuer that people's subjects belong to |
| `public_keys` | P-256 public keys in `PUBLIC KEY` PEM form, several while keys rotate. Key ids are exact and unique. A private key, another curve or an unreadable key raises `InvalidForwardedIdentityPublicKey` |
| `nonce_store` | Required. Where nonces are reserved (see below) |
| `person_directory` | Required. An object with `async find(issuer, subject)` that returns the application's persisted person for the account, or `None`. Never provision people from forwarded headers |
| `tenant_header` | The tenant header the signature covers besides the standard ones; the host's tenant header by default |
| `bearer_verifier` | Verifies a bearer AuthProxy forwards with the envelope (see below). Without one, a forwarded bearer is refused |

The options are checked when the application is built. If they cannot verify any request, building raises `InvalidForwardedIdentityV2Configuration`, or `ForwardedIdentityNonceStoreNotConfigured` when no nonce store is chosen. The same happens when `forwarded_identity` is set too, because v2 is v2 only, and when client-certificate admission is not required.

AuthProxy sends `x-cratis-forwarded-identity-signature: v2.<kid>.<ts>.<nonce>.<sig>`. The signature covers:

- the audience, the key id, the timestamp and the nonce;
- the method and the escaped path;
- the `v1` headers;
- the credential headers: `x-cratis-credential-kind`, `-credential-id`, `-issuer`, `-subject`, `-idp`, `-auth-time`, `-acr`, `-amr`, `-act`, `-grant-id`, `-policy-epoch`, `-sender-binding` and `-forwarded-token-sha256`.

Arc checks, in order:

1. The connection is admitted by its client certificate.
2. There is exactly one `v2` envelope, and it is well formed.
3. It is fresh: from 30 seconds ahead to 60 seconds old.
4. Its key id is configured, and its signature verifies. Low-S and high-S signatures are both accepted.
5. The principal is well formed, and its `userId` is `x-ms-client-principal-id`. For a person, that is also `x-cratis-subject`, a lowercase UUID v4.
6. The credential headers follow the contract. For example, a person needs the realm issuer, `idp`, `auth_time` and `acr`, a service caller has none of them, and an actor needs a grant.
7. A forwarded bearer matches its signed hash.
8. The nonce is reserved.

What a verified request becomes:

- **A direct browser session** (`browser-session`, without an actor or a grant) becomes the person the person directory returns. That person is the principal's `id`, `name` and `sub` claim. The principal also gets the signed tenant (`cratis:tenant`), the credential kind and id, and one `scope` claim per token scope. It has no roles: add them with a roles provider or a claims transformation, as for any caller. `verified_caller_of(principal)` returns every verified fact, such as the account, the assurance, the policy epoch and the sender binding.
- **A forwarded bearer** (`Authorization: Bearer …` with `x-cratis-forwarded-token-sha256`) goes to exactly one verifier. A token that starts with `<key>_pat_` goes to the personal access token verifier, and only under the `pat` credential kind. Every other token goes to the OAuth verifier. The caller is the principal that verifier returns, and only when its account is the signed issuer and subject.
- **Every other kind** is refused, as on .NET: a `pat` without a bearer, an OAuth grant without a bearer, an on-behalf session, a machine principal and a workload.

Some requests are refused even though they verify:

- the signed tenant headers disagree or one is empty;
- the token scopes are malformed;
- the account has no persisted person.

Every refusal is the same `401`. The fixed reason, such as `signature`, `replay` or `hop`, is logged at debug level only. A request that carries forwarded identity is authenticated by a v2 envelope or refused. That includes unsigned headers, `v1` and `v3` envelopes. There is no fallback. A request without forwarded identity is left to your other handlers.

The nonce store reserves `(audience, kid, nonce)` atomically through `ts + 60`. It answers `"reserved"`, `"replayed"` or `"unavailable"`; any other answer, or an error, refuses the request.

`ProcessLocalForwardedIdentityNonceStore` protects one process only. Use it in development and samples. With several replicas, implement `ForwardedIdentityNonceStore` (`async reserve(audience, key_id, nonce, timestamp, now)`) over a store that every replica shares and that survives restarts. With MongoDB, insert one document into a collection with a unique index on the three values and a TTL index on its expiry. A full or unreachable store must answer `"unavailable"`, never evict a live reservation, and never fall back to a local store.

A bearer verifier is an object with `async verify(kind, authorization)`:

- `kind` is `"pat"` or `"oauth"`, and `authorization` is the exact header value. Never log it.
- It returns `ForwardedBearerVerification(kind, issuer, subject, principal)`, or `None` to refuse.

A v2 envelope does not cover `x-cratis-rehearsal` or the availability override headers. A v2 request therefore runs in a rehearsal only when the [switching policy](rehearsals.md#switching-settings) allows it for the verified caller, as on a host reached directly, and Arc on .NET does the same. `ForwardedIdentityV2Headers.includes(name, tenant_header)` tells whether a header belongs to v2, for endpoints that must refuse forwarded identity.

Arc for Python passes every case, accepted and refused, of the [published v2 vectors](https://github.com/Cratis/Arc/blob/main/Documentation/backend/csharp/asp-net-core/forwarded-identity-v2/forwarded-identity-v2-vectors.json) of Arc on .NET. It rebuilds the signed bytes of every accepted case byte for byte.

### Acting on behalf of a user

AuthProxy can start a session in which a support person or an agent acts on behalf of a user. Arc authorizes such a request as the represented user and keeps who acted: the represented user's roles authorize the request, the actor's never do. AuthProxy forwards the represented user in the usual `x-ms-client-principal` headers plus two of its own:

| Header | Carries |
| --- | --- |
| `x-cratis-on-behalf-actor` | The actor's client principal, standard padded base64 of its UTF-8 JSON, in the shape of `x-ms-client-principal` |
| `x-cratis-on-behalf-assertion` | An RS256 compact JSON Web Signature binding the two |

On-behalf forwarding is off until you give AuthProxy's issuer, audience and public signing keys. Until then a request with either header fails authentication; it never continues as the represented user alone.

```python
from cratis_arc.on_behalf import OnBehalfOfOptions, OnBehalfOfSigningKey

arc = Arc(
    "Harbor",
    options=ArcOptions(
        forwarded_identity=ForwardedIdentityOptions(audience="harbor", keys=keys),
        on_behalf_of=OnBehalfOfOptions(
            issuer="https://authproxy.example.com",
            audience="https://harbor.example.com",
            service="harbor",
            signing_keys=[OnBehalfOfSigningKey("authproxy-2026", os.environ["AUTHPROXY_PUBLIC_KEY_PEM"])],
        ),
    ),
)
```

Set `issuer` and `audience` to AuthProxy's `OnBehalf:Attestation:Issuer` and `OnBehalf:Attestation:Audience`, and `service` to the name of the application in AuthProxy's `Services` (empty turns the service check off). Each key is an RSA public key of at least 2048 bits in PEM form; a private key, a short or unreadable key, a duplicate key id or a missing issuer, audience or key makes the configuration unusable, logs an error when the application is built, and refuses every forward. `clock_skew` defaults to 30 seconds.

Arc verifies the assertion exactly as Arc on .NET does. It accepts a forward only when:

1. The assertion is a compact JWS with `alg` `RS256` and a `kid` among the keys, without a `crit` header, and its signature verifies.
2. `iss` is the issuer and `aud` is, or contains, the audience.
3. `nbf` and `exp` are present, now is within them allowing for the clock skew, and the assertion lives at most five minutes.
4. `purpose` is `on-behalf-forward`, and `svc` is the service when one is configured.
5. `principal_hash` is the unpadded base64url SHA-256 of the exact `x-ms-client-principal` value, `sub` is its `userId`, and so is `x-ms-client-principal-id` (decoded from its `UTF-8''` form when it has one).
6. `actor_hash` is the SHA-256 of the exact `x-cratis-on-behalf-actor` value, and `act.sub` is the actor's `userId`, which is not the represented user's.
7. The tenant header, when the request has one, is the assertion's `tenant`; `htm`, when present, is the method; `htu`, when present, is an absolute path equal to the path the application received, compared percent-decoded except that `%2F` stays encoded.
8. `jti` is present and was not accepted before in this process within the assertion's lifetime.

Behind the signed forwarded identity verifier, the envelope must cover both headers too. With `trust_forwarded_identity_headers`, the unsigned headers handler applies the same checks. With [client-certificate admission](#require-authproxys-client-certificate) required, a forward is read only from AuthProxy's own connection; from any other connection the request is anonymous. The first rejected forward in a process is logged as a warning, later ones at debug level. Signed forwarded identity v2 refuses on-behalf sessions, as Arc on .NET does.

The actor is `principal.actor`, a `Principal` with its id, name, roles and identity provider; `principal.is_acted_on_behalf_of` tells whether there is one:

```python
@command
class CloseTicket(BaseModel):
    ticket: str

    def handle(self, context: ArcContext) -> None:
        if context.principal.actor is not None:
            audit.record(self.ticket, acted_by=context.principal.actor.name, on_behalf_of=context.principal.name)
```

An on-behalf session is pinned to a rehearsal like it is to its tenant: it runs in the rehearsal AuthProxy's `v3` proof carries, otherwise in production. A rehearsal or availability overrides it asks for itself are refused as `not-proven`, on a Development host too. With the [Chronicle integration](chronicle.md), events record the actor as the cause, on behalf of the represented user.

### Add what the application knows

Handlers do not combine: the first one that recognizes the request decides who the caller is. The roles your application grants usually come from its own store, not from the credential, so they are added afterwards, whichever handler authenticated the caller. Both steps run once per request, never for an anonymous caller.

A roles provider returns role names. They are added to the roles the principal already has, without duplicates, so nothing the credential carried is removed.

```python
from cratis_arc import AuthenticationRefused, Principal


class RolesFromMembership:
    async def roles(self, principal: Principal, request: AuthenticationRequest) -> list[str]:
        roles = await memberships.roles_of(principal.id)
        if roles is None:
            raise AuthenticationRefused("membership store unavailable")
        return roles


arc.add_roles_provider(RolesFromMembership())
```

A claims transformation returns the whole principal, for anything that is more than roles. It is the counterpart of ASP.NET Core's `IClaimsTransformation`.

```python
from dataclasses import replace

from cratis_arc import Claim


class WithDepartment:
    async def transform(self, principal: Principal, request: AuthenticationRequest) -> Principal:
        department = await directory.department_of(principal.id)
        return replace(principal, claims=(*principal.claims, Claim("department", department)))


arc.add_claims_transformation(WithDepartment())
```

| Step | Runs | Receives |
| --- | --- | --- |
| `add_claims_transformation` | first, in registration order | the principal the handler built, then what the one before returned |
| `add_roles_provider` | after the transformations, in order | the principal with the roles the providers before added |

`/.cratis/me`, role requirements and policies all read the result, for HTTP requests and WebSocket handshakes alike.

Raise `AuthenticationRefused(reason)` when a step cannot complete the principal. The request is refused as not authenticated (401) and the reason is logged, never sent to the caller, so a caller never continues with fewer roles than they have. A principal that is not authenticated, or roles that are not strings, are refused the same way. Any other exception is a server failure (500). Arc caches nothing a step returns; read from a source that is cheap to ask and let it decide how fresh its answer is.

## Authorization

Declare who may run a command, or a read model's queries, on the decorator or with stacked decorators:

```python
from cratis_arc import allow_anonymous, authorize, command, read_model, roles


@command(roles=["Admin"])
class RemoveAuthor(BaseModel): ...


@command
@roles("Admin", "Librarian")
class RetireBook(BaseModel): ...


@read_model
@allow_anonymous
class Catalog(BaseModel): ...
```

| Declaration | The caller must |
| --- | --- |
| nothing | nothing, unless `ArcOptions.require_authentication_by_default` is true |
| `roles=[...]` or `@roles(...)` | be authenticated and hold one of the roles |
| `authorize=policy` or `@authorize(policy, ...)` | be authenticated, and every policy must allow |
| `allow_anonymous=True` or `@allow_anonymous` | nothing, even when authentication is required by default |

`@roles`, `@authorize` and `@allow_anonymous` apply whether they are written above or below `@command`, `@read_model` or `@query`. A query's roles are merged with its read model's, and one of the merged roles is enough.

A denial answers `403` with `isAuthorized: false`; `authorizationFailureReason` says `The caller is not authenticated`, `The caller does not have a required role`, or the policy's reason.

### Declare roles as types

A role can be a type. Derive from `Role`: the class name is the name of the role, and its docstring is the description. This is how availability names audiences, and it keeps the role, what it carries and where it is required together, so a typo is an import error and not a role nobody holds:

```python
from cratis_arc import Role, command, roles


class Reader(Role):
    """Reads the workspace."""


class Maintainer(Role):
    """Runs the workspace."""

    name = "workspace-maintainer"  # pin the name when the role already exists as a claim
    carries = (Reader, "cratis-identity:access-administrator")
    operator_only = True


@command
@roles(Maintainer, Reader)
class RenameWorkspace(BaseModel): ...
```

`@roles` and `roles=[...]` take role types and names alike, so nothing existing changes. A role without a type is declared with `arc.declare_role("Support", "Helps customers", carries=[Reader], operator_only=True)`. Declaring a role twice with different content is refused.

A role for the organization that owns the solution, such as its support staff, is a system owner role. Derive from `SystemOwnerRole` instead of `Role`, or pass `system_owner=True` to `declare_role`. It is surfaced and assignable only in the system owner tenant, and a holder there holds it in every tenant they enter. It is not `operator_only`, which says who may assign a role rather than where. The manifest carries it as `systemOwner`.

```python
class Support(SystemOwnerRole):
    """Helps customers on behalf of the system owner."""
```

`GET /.cratis/authorization` answers the declared roles, ordered by name, and what every command and query requires, as Arc on .NET does. A role that an operation names without a declaration is in it with an empty description. Declaring a role grants it to nobody and changes no check.

### Policies

A policy is a function, sync or async, that asks for what it needs like a handler does, and returns:

| Return | Means |
| --- | --- |
| `True` or `None` | Allowed |
| `False` | Denied |
| a string | Denied, with the string as the reason |

```python
from cratis_arc import ArcContext, authorize, command


def same_tenant_admin(context: ArcContext) -> bool | str:
    if context.principal.claim("tenant_id") != context.tenant_id:
        return "You are not a member of this tenant"
    return context.principal.is_in_role("Admin")


@command
@authorize(same_tenant_admin)
class CloseTenant(BaseModel): ...
```

Policies run before the body is bound. For a command, a parameter annotated `dict` receives the request body as sent, with wire (camelCase) names.

Add a policy by name for what refers to a policy by name, such as the `authorize` of a [rehearsal](rehearsals.md#who-may-select-a-rehearsal):

```python
arc.add_policy("RehearsalUsers", lambda principal: principal.is_in_role("Tester"))
```

### Rules for a whole namespace

Apply roles or policies to every command and query below a namespace, in one place:

```python
arc.authorize_namespace("Library.Admin", roles=["Admin"])
arc.authorize_namespace("Library.Billing", policies=[same_tenant_admin])
```

A namespace rule requires an authenticated caller, and applies even to artifacts that allow anonymous callers.

### Queries scoped to the caller

A query can take the caller's id or user name as a parameter that only the authenticated principal fills: see [Parameters from the caller's identity](queries.md#parameters-from-the-callers-identity).

## Identity

`GET /.cratis/me` tells the frontend who is signed in, for `useIdentity` in `@cratis/arc.react`. Declare one identity details provider to serve it:

```python
from pydantic import BaseModel

from cratis_arc import IdentityContext, IdentityDetails, identity_details_provider


class UserDetails(BaseModel):
    display_name: str
    tenant: str


@identity_details_provider(details=UserDetails)
def provide(context: IdentityContext) -> UserDetails | IdentityDetails:
    if "Banned" in context.roles:
        return IdentityDetails(is_user_authorized=False)
    return UserDetails(display_name=context.name, tenant=context.tenant_id)
```

```json
{"id": "u1", "name": "Ada", "isAuthenticated": true, "isAuthorized": true, "roles": [], "details": {"displayName": "Ada", "tenant": "Default"}}
```

- The provider receives an `IdentityContext` (`principal`, `tenant_id`, `id`, `name`, `roles`, and the operation `context`) and may ask for services. It may be `async`.
- Return the details, or `IdentityDetails(details=..., is_user_authorized=False)` to answer `403`.
- Use `IdentityDetails(details=..., roles=["Reviewer"])` to include extra roles in a successful response. `/.cratis/me` combines these with the principal's roles, drops blanks and duplicates, and sorts case-sensitively in ordinal order without trimming nonblank roles.
  These roles are display only: they do not change the principal or grant access to commands, queries, or policies.
- An anonymous caller gets `401`. Without a provider, `/.cratis/me` answers `404`.
- The identity also reports the current `rehearsal` and what the caller can `switching`; see [Rehearsals](rehearsals.md#what-cratisme-reports).
- Responses are `Cache-Control: no-store, private` and delete the `.cratis-identity` cookie: the identity is always derived from the authenticated principal, never from a cookie the client sends.
- `details=` names the type for `/.cratis/identity-details/schema` and the generated proxy; without it, the return annotation is used when it is a single model. One provider per application.

## Development users and tenants

Tools such as Lens list users to impersonate and tenants to switch to from `/.cratis/users` and `/.cratis/tenants`:

```python
from cratis_arc import DevelopmentTenant, DevelopmentUser

arc.development_users(
    [
        DevelopmentUser(id="u1", name="Ada", roles=["Admin"]),
        DevelopmentUser(id="u2", name="Grace", roles=["Librarian"], claims=[("tenant_id", "acme")]),
    ]
)
arc.development_tenants([DevelopmentTenant(id="acme", name="Acme")])
```

Each also takes a function returning the list, which may ask for services. Listing users is not authentication: Lens signs in as a user by sending the forwarded identity headers, so it works only where those are trusted. Both routes are discovery routes; see [Introspection and Lens](introspection.md).

## Development context

`GET /.cratis/context` tells a tool such as Lens how to present the selected tenant and user, so the tool needs no knowledge of
your setup:

```json
{"tenantHeader": "x-cratis-tenant-id", "replaceIdentityHeaders": false,
 "headers": [{"name": "x-client-id", "value": "{user.id}", "description": "The subject the gateway authenticated"}]}
```

- `tenantHeader` is `TenancyOptions.header` for the `"header"` resolver, and `null` for every other resolver, where a tool
  cannot select a tenant by a header.
- `arc.development_header(name, value, description)` adds a header. A value may use variables the tool fills from the
  selected user and tenant (`{user.id}`, `{user.name}`, `{user.roles}`, `{user.claims.<type>}`, `{tenant.id}`, ...); a header
  it cannot fill is left out, and the developer can override each value in the tool.
- `arc.development_identity_headers()` says the headers carry the identity, so the tool does not send the Microsoft
  `x-ms-client-principal*` ones: use it when your authentication reads other headers.

```python
arc.development_header("x-client-id", "{user.id}", "The subject the gateway authenticated")
arc.development_header("x-org-id", "{user.claims.org_id}")
```

The route is a discovery route, and every Arc implementation serves the same contract.

## Related

- [Tenancy](tenancy.md): resolving a tenant is not authorizing membership.
- [Availability](availability.md): which parts exist for an audience, decided before authorization.
- [Configuration](configuration.md) for `require_authentication_by_default` and `trust_forwarded_identity_headers`.
