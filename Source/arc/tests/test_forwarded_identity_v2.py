# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Signed forwarded identity v2 as an authentication handler and behind an Arc application."""

import base64
import dataclasses
import hashlib
import json
import secrets
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from cratis_arc import Arc, ArcOptions, Principal
from cratis_arc.authentication import AuthenticationRequest, AuthenticationResult
from cratis_arc.forwarded_identity import ForwardedIdentityKey, ForwardedIdentityOptions
from cratis_arc.forwarded_identity_hop import ForwardedIdentityClientCertificateOptions
from cratis_arc.forwarded_identity_v2 import (
    FORMAT,
    ForwardedBearerVerification,
    ForwardedIdentityNonceStoreNotConfigured,
    ForwardedIdentityPublicKey,
    ForwardedIdentityV2Options,
    InvalidForwardedIdentityPublicKey,
    InvalidForwardedIdentityV2Configuration,
    ProcessLocalForwardedIdentityNonceStore,
    SignedForwardedIdentityV2Handler,
    verified_caller_of,
)
from cratis_arc.rehearsals import SwitchingOptions
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from starlette.testclient import TestClient

from .certificates import Authority, bundle
from .rehearsals.fixtures.partners.calling import PartnerApiOptions, PartnerClient

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "forwarded-identity-v2-vectors.json").read_text("utf-8"))
PRIVATE_KEY = serialization.load_pem_private_key(FIXTURE["testKeys"][0]["privateKeyPem"].encode(), password=None)
PUBLIC_KEYS = [ForwardedIdentityPublicKey("k1", FIXTURE["testKeys"][0]["publicKeyPem"])]
AUDIENCE = "example-api"
ISSUER = "https://identity.example.test"
SUBJECT = "8b167ad2-0f89-4c78-9d42-6d4580495d32"
TARGET = "/api/a%2fb/task?x=1"


def b64(value: Any) -> str:
    return base64.b64encode(json.dumps(value, separators=(",", ":")).encode()).decode()


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def browser_session(**changes: str | None) -> dict[str, str]:
    """The covered headers of a direct browser session; ``None`` leaves a header out."""
    headers: dict[str, str | None] = {
        "x-ms-client-principal": b64(
            {
                "identityProvider": "https://login.example.test",
                "userId": SUBJECT,
                "userDetails": "Test User",
                "userRoles": ["user"],
                "claims": [],
            }
        ),
        "x-ms-client-principal-id": SUBJECT,
        "x-ms-client-principal-name": "Test User",
        "x-cratis-token-client-id": "client-test",
        "x-cratis-token-scope": "example:read example:write",
        "x-cratis-tenant-id": "tenant-test",
        "x-cratis-credential-kind": "browser-session",
        "x-cratis-credential-id": "credential-test",
        "x-cratis-issuer": ISSUER,
        "x-cratis-subject": SUBJECT,
        "x-cratis-idp": "https://login.example.test",
        "x-cratis-auth-time": "1699999900",
        "x-cratis-acr": "basic",
        "x-cratis-amr": b64(["pwd"]),
        "x-cratis-policy-epoch": "7",
        "x-cratis-sender-binding": "none",
    }
    headers.update(changes)
    return {name: value for name, value in headers.items() if value is not None}


def sign(
    headers: Mapping[str, str], *, method: str = "POST", target: str = TARGET, timestamp: int | None = None
) -> str:
    """An independent signer, written from the published wire contract."""
    timestamp = int(time.time()) if timestamp is None else timestamp
    nonce = b64url(secrets.token_bytes(16))
    path = target.split("?")[0].replace("%2f", "%2F")

    def frame(value: str) -> str:
        return f"{len(value.encode())}:{value}\n"

    text = FORMAT + "\n" + "".join(frame(v) for v in (AUDIENCE, "k1", str(timestamp), nonce, method, path))
    text += frame(str(len(headers)))
    text += "".join(frame(name) + frame(headers[name].strip()) for name in sorted(headers))
    assert isinstance(PRIVATE_KEY, ec.EllipticCurvePrivateKey)
    r, s = decode_dss_signature(PRIVATE_KEY.sign(text.encode(), ec.ECDSA(hashes.SHA256())))
    return f"v2.k1.{timestamp}.{nonce}.{b64url(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


class People:
    def __init__(self, people: Mapping[tuple[str, str], str] | None = None, fails: bool = False) -> None:
        self.people = {(ISSUER, SUBJECT): "person-1"} if people is None else people
        self.fails = fails

    async def find(self, issuer: str, subject: str) -> str | None:
        if self.fails:
            raise RuntimeError("the directory is down")
        return self.people.get((issuer, subject))


class Bearers:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def verify(self, kind: str, authorization: str) -> ForwardedBearerVerification | None:
        self.calls.append((kind, authorization))
        principal = Principal(id="bearer-person", is_authenticated=True)
        return ForwardedBearerVerification(kind, ISSUER, SUBJECT, principal)  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def authority() -> Authority:
    return Authority()


@pytest.fixture(scope="module")
def hop(authority: Authority, tmp_path_factory: pytest.TempPathFactory) -> ForwardedIdentityClientCertificateOptions:
    path = tmp_path_factory.mktemp("hop") / "authproxy-client-ca.pem"
    path.write_text(bundle(authority))
    return ForwardedIdentityClientCertificateOptions(
        required=True, trusted_certificate_authorities_path=str(path), allowed_dns_names=["proxy.test"]
    )


@pytest.fixture(scope="module")
def peer(authority: Authority) -> list[str]:
    return [authority.leaf()]


def options(**changes: Any) -> ForwardedIdentityV2Options:
    base = ForwardedIdentityV2Options(
        resource="https://api.example.test",
        audience=AUDIENCE,
        realm_issuer=ISSUER,
        public_keys=PUBLIC_KEYS,
        nonce_store=ProcessLocalForwardedIdentityNonceStore(),
        person_directory=People(),
    )
    return dataclasses.replace(base, **changes)


def handler(hop: ForwardedIdentityClientCertificateOptions, **changes: Any) -> SignedForwardedIdentityV2Handler:
    reasons: list[str] = []
    created = SignedForwardedIdentityV2Handler(
        options(**changes), tenant_header="x-cratis-tenant-id", client_certificate=hop, report=reasons.append
    )
    created.reasons = reasons  # type: ignore[attr-defined]
    return created


def request(
    headers: Mapping[str, str],
    *,
    chain: list[str] | None,
    signature: str | None = "sign",
    extra: Mapping[str, str] | None = None,
    target: str = TARGET,
) -> AuthenticationRequest:
    raw = list(headers.items()) + list((extra or {}).items())
    if signature is not None:
        raw.append(("x-cratis-forwarded-identity-signature", sign(headers) if signature == "sign" else signature))
    return AuthenticationRequest(
        headers={k.lower(): v for k, v in raw},
        cookies={},
        query={},
        path=target.split("?")[0],
        method="POST",
        raw_headers=raw,
        raw_target=target,
        client_certificate_chain=chain,
    )


async def authenticate(created: SignedForwardedIdentityV2Handler, sent: AuthenticationRequest) -> AuthenticationResult:
    result: AuthenticationResult = await created.authenticate(sent)
    return result


# -- a direct browser session -------------------------------------------------------------------------------------


async def test_a_direct_browser_session_becomes_its_persisted_person(hop: Any, peer: list[str]) -> None:
    result = await authenticate(handler(hop), request(browser_session(), chain=peer))
    assert result.outcome == "authenticated"
    principal = result.principal
    assert (principal.id, principal.name, principal.roles) == ("person-1", "person-1", ())
    assert principal.identity_provider == "https://login.example.test"
    assert principal.claim("sub") == "person-1"
    assert principal.claim("cratis:tenant") == "tenant-test"
    assert principal.claim("cratis:credential_kind") == "BrowserSession"
    assert principal.claims_of("scope") == ["example:read", "example:write"]
    assert result.rehearsal_proof is None
    caller = verified_caller_of(principal)
    assert caller is not None
    assert (caller.issuer, caller.subject, caller.person) == (ISSUER, SUBJECT, "person-1")
    assert (caller.credential_kind, caller.credential_id, caller.contract_version) == (
        "browser-session",
        "credential-test",
        "1",
    )
    assert (caller.resource, caller.audience) == ("https://api.example.test", AUDIENCE)
    assert (caller.auth_time, caller.acr, caller.amr, caller.policy_epoch) == (1699999900, "basic", ("pwd",), 7)
    assert (caller.tenant, caller.client_id, caller.sender_binding) == ("tenant-test", "client-test", None)
    assert verified_caller_of(Principal(id="x")) is None


async def test_a_request_without_forwarded_identity_is_anonymous(hop: Any, peer: list[str]) -> None:
    sent = request({"x-cratis-tenant-id": "tenant-test"}, chain=peer, signature=None)
    assert (await authenticate(handler(hop), sent)).outcome == "anonymous"


@pytest.mark.parametrize("chain", [None, [], "other"], ids=["no-tls", "no-certificate", "untrusted"])
async def test_a_hop_that_is_not_admitted_is_refused(hop: Any, chain: Any) -> None:
    created = handler(hop)
    chain = [Authority("Other").leaf()] if chain == "other" else chain
    assert (await authenticate(created, request(browser_session(), chain=chain))).outcome == "failed"
    assert created.reasons == ["hop"]  # type: ignore[attr-defined]


async def test_a_nonce_is_accepted_once(hop: Any, peer: list[str]) -> None:
    created = handler(hop)
    sent = request(browser_session(), chain=peer)
    assert (await authenticate(created, sent)).outcome == "authenticated"
    assert (await authenticate(created, sent)).outcome == "failed"
    assert created.reasons == ["replay"]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "signature, extra, reason",
    [
        (None, None, "format"),
        (
            "v1.k1.1700000000.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            None,
            "version",
        ),
        ("v2.k1.1700000000.AAAAAAAAAAAAAAAAAAAAAA." + "A" * 86, None, "freshness"),
        ("sign", {"X-Cratis-Tenant-Id": "tenant-test"}, "headers"),
        ("sign", {"x-cratis-forwarded-identity-signature": "v2.again"}, "format"),
    ],
    ids=["unsigned", "v1", "stale", "repeated-covered-header", "two-signatures"],
)
async def test_v2_only_refuses_everything_else(
    hop: Any, peer: list[str], signature: str | None, extra: Mapping[str, str] | None, reason: str
) -> None:
    created = handler(hop)
    assert (
        await authenticate(created, request(browser_session(), chain=peer, signature=signature, extra=extra))
    ).outcome == "failed"
    assert created.reasons == [reason]  # type: ignore[attr-defined]


async def test_a_covered_header_changed_after_signing_is_refused(hop: Any, peer: list[str]) -> None:
    created = handler(hop)
    signature = sign(browser_session())
    changed = request(browser_session(**{"x-cratis-tenant-id": "another"}), chain=peer, signature=signature)
    assert (await authenticate(created, changed)).outcome == "failed"
    assert created.reasons == ["signature"]  # type: ignore[attr-defined]


GRANT = {"x-cratis-act": b64({"iss": "https://actors.example.test", "sub": "agent-7"}), "x-cratis-grant-id": "grant-1"}


@pytest.mark.parametrize(
    "changes, extra, reason",
    [
        ({"x-cratis-credential-kind": "pat"}, None, "credential"),
        ({"x-cratis-credential-kind": "oauth-grant"}, None, "unsupported-profile"),
        ({"x-cratis-credential-kind": "on-behalf-session", **GRANT}, None, "unsupported-profile"),
        (GRANT, None, "unsupported-profile"),
        ({"x-cratis-grant-id": "grant-1"}, None, "unsupported-profile"),
        ({"x-cratis-on-behalf-actor": "e30="}, None, "unsupported-profile"),
        ({"tenant-id": "another"}, None, "tenant-mismatch"),
        ({"x-cratis-tenant-id": ""}, None, "tenant-mismatch"),
        ({"x-cratis-token-scope": "a a"}, None, "metadata"),
        ({"x-cratis-token-scope": 'a "b"'}, None, "metadata"),
        ({"x-cratis-token-client-id": ""}, None, "metadata"),
        ({"x-cratis-issuer": "https://other.example.test"}, None, "metadata"),
    ],
    ids=[
        "pat-without-bearer",
        "oauth-without-bearer",
        "on-behalf-session",
        "browser-with-actor",
        "browser-with-grant",
        "browser-with-on-behalf-headers",
        "disagreeing-tenants",
        "empty-tenant",
        "repeated-scope",
        "quoted-scope",
        "empty-client",
        "other-realm",
    ],
)
async def test_only_a_direct_browser_session_builds_a_caller(
    hop: Any, peer: list[str], changes: dict[str, str], extra: Any, reason: str
) -> None:
    created = handler(hop)
    assert (await authenticate(created, request(browser_session(**changes), chain=peer, extra=extra))).outcome == (
        "failed"
    )
    assert created.reasons == [reason]  # type: ignore[attr-defined]


@pytest.mark.parametrize("people", [People({}), People(fails=True)], ids=["not-found", "unavailable"])
async def test_an_account_without_a_persisted_person_is_refused(hop: Any, peer: list[str], people: People) -> None:
    created = handler(hop, person_directory=people)
    assert (await authenticate(created, request(browser_session(), chain=peer))).outcome == "failed"
    assert created.reasons == ["missing-required-field"]  # type: ignore[attr-defined]


async def test_a_session_without_a_signed_tenant_has_no_tenant(hop: Any, peer: list[str]) -> None:
    result = await authenticate(handler(hop), request(browser_session(**{"x-cratis-tenant-id": None}), chain=peer))
    caller = verified_caller_of(result.principal)
    assert caller is not None and caller.tenant is None
    assert result.principal.claim("cratis:tenant") is None


# -- a forwarded bearer -------------------------------------------------------------------------------------------


def bearer(token: str = "eyJ.token.sig", **changes: str | None) -> tuple[dict[str, str], dict[str, str]]:
    digest = b64url(hashlib.sha256(token.encode()).digest())
    headers = browser_session(**{"x-cratis-credential-kind": "oauth-grant", "x-cratis-forwarded-token-sha256": digest})
    headers.update({k: v for k, v in changes.items() if v is not None})
    return headers, {"Authorization": f"Bearer {token}"}


async def test_a_forwarded_bearer_becomes_the_caller_its_own_verifier_builds(hop: Any, peer: list[str]) -> None:
    bearers = Bearers()
    headers, authorization = bearer()
    result = await authenticate(
        handler(hop, bearer_verifier=bearers), request(headers, chain=peer, extra=authorization)
    )
    assert result.outcome == "authenticated" and result.principal.id == "bearer-person"
    assert bearers.calls == [("oauth", "Bearer eyJ.token.sig")]


async def test_a_pat_namespace_bearer_goes_to_the_pat_verifier(hop: Any, peer: list[str]) -> None:
    bearers = Bearers()
    headers, authorization = bearer("cratis_pat_abc123", **{"x-cratis-credential-kind": "pat"})
    created = handler(hop, bearer_verifier=bearers)
    result = await authenticate(created, request(headers, chain=peer, extra=authorization))
    assert result.outcome == "authenticated" and bearers.calls[0][0] == "pat"


async def test_a_forwarded_bearer_without_a_verifier_is_refused(hop: Any, peer: list[str]) -> None:
    created = handler(hop)
    headers, authorization = bearer()
    assert (await authenticate(created, request(headers, chain=peer, extra=authorization))).outcome == "failed"
    assert created.reasons == ["credential"]  # type: ignore[attr-defined]


async def test_a_bearer_that_does_not_match_its_signed_hash_is_refused(hop: Any, peer: list[str]) -> None:
    bearers = Bearers()
    created = handler(hop, bearer_verifier=bearers)
    headers, _ = bearer()
    sent = request(headers, chain=peer, extra={"Authorization": "Bearer another"})
    assert (await authenticate(created, sent)).outcome == "failed"
    assert created.reasons == ["credential"] and bearers.calls == []  # type: ignore[attr-defined]


# -- configuration ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes, error",
    [
        ({"nonce_store": None}, ForwardedIdentityNonceStoreNotConfigured),
        ({"person_directory": None}, InvalidForwardedIdentityV2Configuration),
        ({"public_keys": ()}, InvalidForwardedIdentityV2Configuration),
        ({"realm_issuer": " "}, InvalidForwardedIdentityV2Configuration),
        ({"resource": ""}, InvalidForwardedIdentityV2Configuration),
        ({"audience": "https://api.example.test"}, InvalidForwardedIdentityV2Configuration),
        ({"audience": "example--api"}, InvalidForwardedIdentityV2Configuration),
        ({"public_keys": PUBLIC_KEYS * 2}, InvalidForwardedIdentityPublicKey),
        (
            {"public_keys": [ForwardedIdentityPublicKey("k1", FIXTURE["testKeys"][0]["privateKeyPem"])]},
            InvalidForwardedIdentityPublicKey,
        ),
    ],
    ids=[
        "no-nonce-store",
        "no-person-directory",
        "no-keys",
        "no-realm-issuer",
        "no-resource",
        "resource-as-audience",
        "malformed-audience",
        "duplicate-key",
        "private-key",
    ],
)
def test_options_that_cannot_verify_are_refused(hop: Any, changes: dict[str, Any], error: type[Exception]) -> None:
    with pytest.raises(error):
        handler(hop, **changes)


def test_v2_is_v2_only_and_requires_the_hop(hop: Any) -> None:
    v1 = ForwardedIdentityOptions("arc-test", [ForwardedIdentityKey("k1", base64.b64encode(bytes(32)).decode())])
    with pytest.raises(InvalidForwardedIdentityV2Configuration):
        Arc("V2", packages=[], options=ArcOptions(forwarded_identity_v2=options(), forwarded_identity=v1)).build()
    with pytest.raises(InvalidForwardedIdentityV2Configuration):
        Arc("V2", packages=[], options=ArcOptions(forwarded_identity_v2=options())).build()
    with pytest.raises(InvalidForwardedIdentityV2Configuration):
        Arc(
            "V2",
            packages=[],
            options=ArcOptions(
                forwarded_identity_v2=options(),
                forwarded_identity_client_certificate=dataclasses.replace(hop, required=False),
            ),
        ).build()


# -- behind AuthProxy ---------------------------------------------------------------------------------------------

PACKAGE = "tests.rehearsals.fixtures"
CALL = "/api/partners/calling/call-partner"


def application(hop: Any, **switching: Any) -> Arc:
    arc = Arc(
        "Partners",
        packages=[PACKAGE],
        options=ArcOptions(
            segments_to_skip=3,
            environment="Production",
            forwarded_identity_v2=options(),
            forwarded_identity_client_certificate=hop,
            switching=SwitchingOptions(**switching),
        ),
    ).with_rehearsal("Staging", authorize=lambda: True)
    arc.add_rehearsal_options(PartnerApiOptions, "PartnerApi")
    arc.add_per_rehearsal(PartnerClient, "PartnerApi", lambda section: PartnerClient(section.get("BaseUrl", "")))
    return arc


def over_tls(app: Any, chain: list[str] | None) -> Any:
    """The application behind an ASGI server that reports the peer's certificate through the ASGI TLS extension."""

    async def served(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket") and chain is not None:
            extensions = {**(scope.get("extensions") or {}), "tls": {"client_cert_chain": chain}}
            scope = {**scope, "extensions": extensions}
        await app(scope, receive, send)

    return served


def signed(target: str = CALL, **changes: str | None) -> dict[str, str]:
    headers = browser_session(**changes)
    return {**headers, "x-cratis-forwarded-identity-signature": sign(headers, target=target)}


def test_a_verified_caller_runs_the_command_and_anything_else_is_refused(hop: Any, peer: list[str]) -> None:
    with TestClient(over_tls(application(hop).asgi(), peer)) as client:
        assert client.post(CALL, json={}, headers=signed()).status_code == 200
        unsigned = browser_session()
        assert client.post(CALL, json={}, headers=unsigned).status_code == 401
        replayed = signed()
        assert client.post(CALL, json={}, headers=replayed).status_code == 200
        assert client.post(CALL, json={}, headers=replayed).status_code == 401
    with TestClient(over_tls(application(hop).asgi(), None)) as client:
        assert client.post(CALL, json={}, headers=signed()).status_code == 401


def test_v2_proves_no_rehearsal_so_the_switching_policy_decides(hop: Any, peer: list[str]) -> None:
    with TestClient(over_tls(application(hop).asgi(), peer)) as client:
        refused = client.post(CALL, json={}, headers={**signed(), "x-cratis-rehearsal": "Staging"})
        assert (refused.status_code, refused.json()) == (403, {"refusal": "switching-not-allowed"})
        production = client.post(CALL, json={}, headers=signed())
        assert production.json()["response"]["rehearsal"] is None
    with TestClient(over_tls(application(hop, allow_rehearsal_switching=True).asgi(), peer)) as client:
        allowed = client.post(CALL, json={}, headers={**signed(), "x-cratis-rehearsal": "Staging"})
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["response"]["rehearsal"] == "Staging"
