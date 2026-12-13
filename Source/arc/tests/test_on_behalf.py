# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""On-behalf forwards, verified as Arc on .NET verifies them.

Assertions are signed with the ``cryptography`` package, independently of Arc's own RS256 verification.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from cratis_arc import Arc, ArcContext, ArcOptions, command
from cratis_arc.authentication import AuthenticationRequest, AuthenticationResult, ForwardedIdentityHandler
from cratis_arc.on_behalf import (
    ACTOR_HEADER,
    ASSERTION_HEADER,
    OnBehalfOfFailures,
    OnBehalfOfOptions,
    OnBehalfOfReplayCache,
    OnBehalfOfSigningKey,
    OnBehalfOfSigningKeys,
    normalize_path,
    read_public_key,
    sha256_of,
    verify_rs256,
)
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import BaseModel
from starlette.testclient import TestClient

ISSUER = "https://authproxy.example.com"
AUDIENCE = "https://app.example.com"
KEY_ID = "authproxy-2026"
NOW = 1_700_000_000

SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
UNKNOWN_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def public_pem(key: rsa.RSAPrivateKey, form: str = "spki") -> str:
    encoding = serialization.PublicFormat.SubjectPublicKeyInfo if form == "spki" else serialization.PublicFormat.PKCS1
    return key.public_key().public_bytes(serialization.Encoding.PEM, encoding).decode()


OPTIONS = OnBehalfOfOptions(ISSUER, AUDIENCE, [OnBehalfOfSigningKey(KEY_ID, public_pem(SIGNING_KEY))])


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def client_principal(user_id: str, name: str, roles: list[str] | None = None, **extra: Any) -> str:
    document = {
        "identityProvider": "aad",
        "userId": user_id,
        "userDetails": name,
        "userRoles": roles or [],
        "claims": [],
        **extra,
    }
    return base64.b64encode(json.dumps(document).encode()).decode()


USER = client_principal("user-id", "user@example.com", ["customer"])
ACTOR = client_principal("support-person-id", "support@example.com", ["support"])


def claims_for(principal: str = USER, actor: str = ACTOR, **overrides: Any) -> dict[str, Any]:
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": NOW,
        "nbf": NOW,
        "exp": NOW + 60,
        "jti": uuid.uuid4().hex,
        "purpose": "on-behalf-forward",
        "sub": "user-id",
        "act": {"sub": "support-person-id", "idp": "aad"},
        "principal_hash": encode(hashlib.sha256(principal.encode()).digest()),
        "actor_hash": encode(hashlib.sha256(actor.encode()).digest()),
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def sign(
    claims: Mapping[str, Any],
    *,
    key: rsa.RSAPrivateKey = SIGNING_KEY,
    key_id: str = KEY_ID,
    header: Mapping[str, Any] | None = None,
) -> str:
    protected = encode(json.dumps(header or {"alg": "RS256", "kid": key_id, "typ": "JWT"}).encode())
    payload = encode(json.dumps(dict(claims)).encode())
    signature = key.sign(f"{protected}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{protected}.{payload}.{encode(signature)}"


def forward(assertion: str | None = None, **headers: str) -> dict[str, str]:
    sent = {
        "x-ms-client-principal": USER,
        "x-ms-client-principal-id": "user-id",
        "x-ms-client-principal-name": "user@example.com",
        ACTOR_HEADER: ACTOR,
        ASSERTION_HEADER: assertion if assertion is not None else sign(claims_for()),
    }
    sent.update(headers)
    return {k: v for k, v in sent.items() if v != ""}


def request(headers: Mapping[str, str], *, method: str = "POST", target: str = "/api/tickets/close") -> Any:
    return AuthenticationRequest(
        headers={k.lower(): v for k, v in headers.items()},
        cookies={},
        query={},
        path=target.split("?")[0],
        method=method,
        raw_headers=list(headers.items()),
        raw_target=target,
    )


def handler(options: OnBehalfOfOptions | None = OPTIONS, now: float = NOW, **extra: Any) -> ForwardedIdentityHandler:
    return ForwardedIdentityHandler(options, now=lambda: now, replays=OnBehalfOfReplayCache(), **extra)


async def authenticate(sent: Any, using: ForwardedIdentityHandler | None = None) -> AuthenticationResult:
    return await (using or handler()).authenticate(sent)


# -- RS256 ------------------------------------------------------------------------------------------------------------


def test_rs256_signatures_verify_against_the_public_key_only() -> None:
    key = read_public_key(public_pem(SIGNING_KEY))
    assert key is not None and key.size == 2048
    signature = SIGNING_KEY.sign(b"data", padding.PKCS1v15(), hashes.SHA256())
    assert verify_rs256(key, b"data", signature)
    assert not verify_rs256(key, b"other", signature)
    assert not verify_rs256(key, b"data", UNKNOWN_KEY.sign(b"data", padding.PKCS1v15(), hashes.SHA256()))
    assert not verify_rs256(key, b"data", signature[:-1])
    pss = SIGNING_KEY.sign(b"data", padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
    assert not verify_rs256(key, b"data", pss)


def test_a_pkcs1_public_key_reads_like_a_subject_public_key_info() -> None:
    assert read_public_key(public_pem(SIGNING_KEY, "pkcs1")) == read_public_key(public_pem(SIGNING_KEY))
    assert read_public_key("not a key") is None


@pytest.mark.parametrize(
    ("options", "problem"),
    [
        (OnBehalfOfOptions("", AUDIENCE, OPTIONS.signing_keys), "an issuer and an audience are required"),
        (OnBehalfOfOptions(ISSUER, " ", OPTIONS.signing_keys), "an issuer and an audience are required"),
        (OnBehalfOfOptions(ISSUER, AUDIENCE, []), "at least one signing key is required"),
        (
            OnBehalfOfOptions(ISSUER, AUDIENCE, [OnBehalfOfSigningKey(" ", public_pem(SIGNING_KEY))]),
            "every signing key needs a key identifier",
        ),
        (
            OnBehalfOfOptions(
                ISSUER,
                AUDIENCE,
                [
                    OnBehalfOfSigningKey(
                        "k",
                        SIGNING_KEY.private_bytes(
                            serialization.Encoding.PEM,
                            serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption(),
                        ).decode(),
                    )
                ],
            ),
            "the signing key 'k' is a private key - configure the public key only",
        ),
        (
            OnBehalfOfOptions(ISSUER, AUDIENCE, [OnBehalfOfSigningKey("k", "-----BEGIN CERTIFICATE-----")]),
            "the signing key 'k' is not an RSA public key in PEM form",
        ),
        (
            OnBehalfOfOptions(
                ISSUER,
                AUDIENCE,
                [OnBehalfOfSigningKey("k", public_pem(rsa.generate_private_key(public_exponent=65537, key_size=1024)))],
            ),
            "the signing key 'k' is shorter than 2048 bits",
        ),
        (
            OnBehalfOfOptions(
                ISSUER,
                AUDIENCE,
                [
                    OnBehalfOfSigningKey("k", public_pem(SIGNING_KEY)),
                    OnBehalfOfSigningKey("k", public_pem(UNKNOWN_KEY)),
                ],
            ),
            "the key identifier 'k' is configured more than once",
        ),
    ],
)
async def test_unusable_configuration_refuses_every_forward(options: OnBehalfOfOptions, problem: str) -> None:
    assert OnBehalfOfSigningKeys.of(options).problem == problem
    result = await authenticate(request(forward()), handler(options))
    assert (result.outcome, result.reason) == ("failed", f"{OnBehalfOfFailures.MISCONFIGURED}: {problem}")


# -- a verified forward -----------------------------------------------------------------------------------------------


async def test_a_verified_forward_authenticates_the_represented_user_with_the_actor() -> None:
    result = await authenticate(request(forward()))
    assert result.outcome == "authenticated", result.reason
    principal = result.principal
    assert (principal.id, principal.name, principal.roles) == ("user-id", "user@example.com", ("customer",))
    assert principal.is_acted_on_behalf_of
    actor = principal.actor
    assert actor is not None
    assert (actor.id, actor.name, actor.roles, actor.identity_provider) == (
        "support-person-id",
        "support@example.com",
        ("support",),
        "aad",
    )
    assert actor.claim("sub") == "support-person-id"


async def test_an_assertion_may_bind_the_tenant_method_target_service_and_an_audience_list() -> None:
    claims = claims_for(tenant="acme", htm="POST", htu="/api/tickets/a%2fb", svc="portal", aud=["other", AUDIENCE])
    sent = request(forward(sign(claims), **{"x-cratis-tenant-id": "acme"}), target="/api/tickets/a%2Fb?x=1")
    options = OnBehalfOfOptions(ISSUER, AUDIENCE, OPTIONS.signing_keys, service="portal")
    result = await authenticate(sent, handler(options, tenant_header="x-cratis-tenant-id"))
    assert result.outcome == "authenticated", result.reason


async def test_the_represented_user_id_may_be_rfc_8187_encoded() -> None:
    principal = client_principal("bjørn", "bjørn@example.com")
    claims = claims_for(principal, sub="bjørn")
    sent = forward(
        sign(claims),
        **{"x-ms-client-principal": principal, "x-ms-client-principal-id": "UTF-8''bj%C3%B8rn"},
    )
    result = await authenticate(request(sent))
    assert result.outcome == "authenticated", result.reason


# -- rejected forwards ------------------------------------------------------------------------------------------------


def signed(**overrides: Any) -> str:
    return sign(claims_for(**overrides))


REJECTIONS: list[tuple[str, Callable[[], Any], str]] = [
    ("no assertion", lambda: request(forward(**{ASSERTION_HEADER: ""})), OnBehalfOfFailures.MISSING_ASSERTION),
    ("no actor", lambda: request(forward(**{ACTOR_HEADER: ""})), OnBehalfOfFailures.MISSING_ACTOR),
    (
        "no represented user",
        lambda: request({k: v for k, v in forward().items() if k != "x-ms-client-principal"}),
        OnBehalfOfFailures.MISSING_REPRESENTED_USER,
    ),
    (
        "a repeated actor",
        lambda: request({**forward(), "X-Cratis-On-Behalf-Actor": ACTOR}),
        OnBehalfOfFailures.REPEATED_HEADER,
    ),
    ("not three parts", lambda: request(forward("a.b")), OnBehalfOfFailures.MALFORMED_ASSERTION),
    ("not base64url", lambda: request(forward("a.b.c+")), OnBehalfOfFailures.MALFORMED_ASSERTION),
    (
        "a crit header",
        lambda: request(forward(sign(claims_for(), header={"alg": "RS256", "kid": KEY_ID, "crit": ["x"]}))),
        OnBehalfOfFailures.MALFORMED_ASSERTION,
    ),
    (
        "another algorithm",
        lambda: request(forward(sign(claims_for(), header={"alg": "RS512", "kid": KEY_ID}))),
        OnBehalfOfFailures.UNSUPPORTED_ALGORITHM,
    ),
    (
        "an unknown key",
        lambda: request(forward(sign(claims_for(), key_id="other"))),
        OnBehalfOfFailures.UNKNOWN_SIGNING_KEY,
    ),
    (
        "another key's signature",
        lambda: request(forward(sign(claims_for(), key=UNKNOWN_KEY))),
        OnBehalfOfFailures.INVALID_SIGNATURE,
    ),
    ("another issuer", lambda: request(forward(signed(iss="https://other"))), OnBehalfOfFailures.INVALID_ISSUER),
    ("another audience", lambda: request(forward(signed(aud=["other"]))), OnBehalfOfFailures.INVALID_AUDIENCE),
    ("no nbf", lambda: request(forward(signed(nbf=None))), OnBehalfOfFailures.MISSING_LIFETIME),
    ("a text exp", lambda: request(forward(signed(exp="later"))), OnBehalfOfFailures.MISSING_LIFETIME),
    (
        "more than five minutes",
        lambda: request(forward(signed(iat=NOW - 1, exp=NOW + 300))),
        OnBehalfOfFailures.LIFETIME_TOO_LONG,
    ),
    ("not yet valid", lambda: request(forward(signed(nbf=NOW + 31, exp=NOW + 90))), OnBehalfOfFailures.NOT_YET_VALID),
    ("expired", lambda: request(forward(signed(nbf=NOW - 90, iat=None, exp=NOW - 30))), OnBehalfOfFailures.EXPIRED),
    ("another purpose", lambda: request(forward(signed(purpose="login"))), OnBehalfOfFailures.WRONG_PURPOSE),
    ("no jti", lambda: request(forward(signed(jti=None))), OnBehalfOfFailures.MISSING_TOKEN_ID),
    ("another user", lambda: request(forward(signed(sub="other"))), OnBehalfOfFailures.PRINCIPAL_MISMATCH),
    (
        "another principal header",
        lambda: request(forward(signed(principal_hash=sha256_of("other")))),
        OnBehalfOfFailures.PRINCIPAL_MISMATCH,
    ),
    (
        "a principal id of another user",
        lambda: request(forward(**{"x-ms-client-principal-id": "other"})),
        OnBehalfOfFailures.PRINCIPAL_MISMATCH,
    ),
    (
        "another actor header",
        lambda: request(forward(**{ACTOR_HEADER: client_principal("support-person-id", "changed")})),
        OnBehalfOfFailures.ACTOR_MISMATCH,
    ),
    ("no act", lambda: request(forward(signed(act=None))), OnBehalfOfFailures.ACTOR_MISMATCH),
    (
        "an actor that is not the signed one",
        lambda: request(forward(signed(act={"sub": "someone-else"}))),
        OnBehalfOfFailures.ACTOR_MISMATCH,
    ),
    (
        "another tenant",
        lambda: request(forward(signed(tenant="other"), **{"x-cratis-tenant-id": "acme"})),
        OnBehalfOfFailures.TENANT_MISMATCH,
    ),
    (
        "no tenant for a tenant header",
        lambda: request(forward(signed(), **{"x-cratis-tenant-id": "acme"})),
        OnBehalfOfFailures.TENANT_MISMATCH,
    ),
    ("another method", lambda: request(forward(signed(htm="GET"))), OnBehalfOfFailures.METHOD_MISMATCH),
    ("another target", lambda: request(forward(signed(htu="/api/other"))), OnBehalfOfFailures.TARGET_MISMATCH),
    (
        "a full URL as target",
        lambda: request(forward(signed(htu="https://app.example.com/api/tickets/close"))),
        OnBehalfOfFailures.TARGET_MISMATCH,
    ),
    (
        "an encoded slash for a slash",
        lambda: request(forward(signed(htu="/api/tickets%2Fclose"))),
        OnBehalfOfFailures.TARGET_MISMATCH,
    ),
]


@pytest.mark.parametrize(("case", "sent", "failure"), REJECTIONS, ids=[r[0] for r in REJECTIONS])
async def test_a_forward_that_fails_a_check_is_not_authenticated(
    case: str, sent: Callable[[], Any], failure: str
) -> None:
    result = await authenticate(sent(), handler(tenant_header="x-cratis-tenant-id"))
    assert (result.outcome, result.reason) == ("failed", failure)
    assert result.principal.actor is None


async def test_an_actor_that_is_not_a_client_principal_is_rejected() -> None:
    actor = base64.b64encode(b'{"userDetails": "x"}').decode()
    result = await authenticate(request(forward(sign(claims_for(actor=actor)), **{ACTOR_HEADER: actor})))
    assert (result.outcome, result.reason) == ("failed", OnBehalfOfFailures.INVALID_ACTOR)


async def test_an_identity_cannot_act_on_behalf_of_itself() -> None:
    actor = client_principal("user-id", "user@example.com")
    claims = claims_for(actor=actor, act={"sub": "user-id"})
    result = await authenticate(request(forward(sign(claims), **{ACTOR_HEADER: actor})))
    assert (result.outcome, result.reason) == ("failed", OnBehalfOfFailures.ACTOR_IS_REPRESENTED_USER)


async def test_an_assertion_is_accepted_once_within_its_lifetime() -> None:
    verifier = handler()
    sent = request(forward())
    assert (await authenticate(sent, verifier)).outcome == "authenticated"
    assert (await authenticate(sent, verifier)).reason == OnBehalfOfFailures.REPLAYED


async def test_the_clock_skew_applies_to_both_ends() -> None:
    late = request(forward(signed(nbf=NOW - 59, iat=None, exp=NOW - 29)))
    assert (await authenticate(late)).outcome == "authenticated"
    early = request(forward(signed(nbf=NOW + 30, exp=NOW + 60)))
    assert (await authenticate(early)).outcome == "authenticated"


async def test_on_behalf_headers_without_on_behalf_forwarding_fail_authentication() -> None:
    result = await authenticate(request(forward()), handler(None))
    assert (result.outcome, result.reason) == ("failed", OnBehalfOfFailures.NOT_ENABLED)
    disabled = OnBehalfOfOptions(ISSUER, AUDIENCE, OPTIONS.signing_keys, enabled=False)
    assert (await authenticate(request(forward()), handler(disabled))).reason == OnBehalfOfFailures.NOT_ENABLED


def test_paths_compare_decoded_except_for_an_encoded_slash() -> None:
    assert normalize_path("/a%20b/%C3%B8") == "/a b/ø"
    assert normalize_path("/a%2fb") == normalize_path("/a%2Fb") == "/a%2Fb"
    assert normalize_path("/a%2fb") != normalize_path("/a/b")
    assert normalize_path("/%FF") is None


# -- through the application ------------------------------------------------------------------------------------------


@command
class CloseTicket(BaseModel):
    ticket: str

    def handle(self, context: ArcContext) -> None:
        actor = context.principal.actor
        CLOSED.append((self.ticket, context.principal.id, actor.id if actor else None, context.rehearsal.name))


CLOSED: list[Any] = []


def application(**options: Any) -> Arc:
    arc_options = ArcOptions(
        environment=options.pop("environment", "Production"),
        trust_forwarded_identity_headers=True,
        on_behalf_of=options.pop("on_behalf_of", OnBehalfOfOptions(ISSUER, AUDIENCE, OPTIONS.signing_keys)),
        segments_to_skip=0,
        **options,
    )
    return Arc("Support", packages=["tests.test_on_behalf"], options=arc_options).with_rehearsal("Staging")


def live_forward(target: str, **extra: str) -> dict[str, str]:
    now = int(time.time())
    return forward(sign(claims_for(iat=now, nbf=now, exp=now + 60, htu=target)), **extra)


ROUTE = "/api/tests/test-on-behalf/close-ticket"


def test_an_application_verifies_the_forward_and_knows_the_actor() -> None:
    arc = application(require_authentication_by_default=True)
    CLOSED.clear()
    with TestClient(arc.asgi()) as client:
        accepted = client.post(ROUTE, json={"ticket": "t1"}, headers=live_forward(ROUTE))
        assert accepted.status_code == 200, accepted.text
        forged = forward(sign(claims_for(), key=UNKNOWN_KEY))
        assert client.post(ROUTE, json={"ticket": "t2"}, headers=forged).status_code == 401
    assert CLOSED == [("t1", "user-id", "support-person-id", None)]


def test_an_on_behalf_session_cannot_ask_for_a_rehearsal_itself() -> None:
    arc = application(environment="Development")
    CLOSED.clear()
    with TestClient(arc.asgi()) as client:
        in_staging = live_forward(ROUTE, **{"x-cratis-rehearsal": "Staging"})
        refused = client.post(ROUTE, json={"ticket": "t1"}, headers=in_staging)
        assert refused.status_code == 403, refused.text
        assert refused.json() == {"refusal": "not-proven"}
        accepted = client.post(ROUTE, json={"ticket": "t2"}, headers=live_forward(ROUTE))
        assert accepted.status_code == 200, accepted.text
        # Without on-behalf headers, Development still accepts the rehearsal header as sent.
        user = {k: v for k, v in in_staging.items() if not k.startswith("x-cratis-on-behalf")}
        assert client.post(ROUTE, json={"ticket": "t3"}, headers=user).status_code == 200
    assert CLOSED == [("t2", "user-id", "support-person-id", None), ("t3", "user-id", None, "Staging")]
