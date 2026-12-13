# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Mapping
from typing import Any

import pytest
from cratis_arc import Arc, ArcOptions
from cratis_arc.authentication import AuthenticationRequest, AuthenticationResult
from cratis_arc.forwarded_identity import (
    ForwardedIdentityKey,
    ForwardedIdentityOptions,
    ForwardedIdentityReplayCache,
    ForwardedRehearsalProof,
    InvalidForwardedIdentityConfiguration,
    SignedForwardedIdentityHandler,
    canonical_path,
    canonicalize,
    capture,
    decode_header_value,
    parse_envelope,
)
from cratis_arc.rehearsals import SwitchingOptions
from starlette.testclient import TestClient

from .rehearsals.fixtures.partners.calling import PartnerApiOptions, PartnerClient

# An independent signer, written from the published wire contract, with its public test-only interoperability material.
VECTOR_KEY = bytes(range(32))
VECTOR_TIME = 1_700_000_000
VECTOR_PRINCIPAL = base64.b64encode(
    b'{"identityProvider":"aad","userId":"u","userDetails":"n","userRoles":[],"claims":[]}'
).decode()
VECTOR_OVERRIDES = "v1.0123456789abcdef.AQ"
REHEARSAL = {
    "x-cratis-rehearsal": "Staging",
    "x-cratis-availability-overrides": VECTOR_OVERRIDES,
    "x-cratis-availability-override-permission": "narrow",
}


def nonce(byte: int) -> str:
    return base64.urlsafe_b64encode(bytes([byte]) * 32).decode().rstrip("=")


def identity(**extra: str) -> dict[str, str]:
    return {
        "x-ms-client-principal": VECTOR_PRINCIPAL,
        "x-ms-client-principal-id": "u",
        "x-ms-client-principal-name": "n",
        **extra,
    }


def frame(value: str) -> str:
    return f"{len(value.encode())}:{value}\n"


def canonical_text(
    *,
    version: str = "v1",
    audience: str = "arc-test",
    key_id: str = "k1",
    timestamp: int = VECTOR_TIME,
    nonce_text: str | None = None,
    method: str = "POST",
    target: str = "/base/a%2fb?x=1",
    headers: Mapping[str, str] | None = None,
) -> str:
    headers = identity() if headers is None else headers
    names = sorted(headers)
    escaped: list[str] = []
    index = 0
    raw = target.split("?")[0]
    while index < len(raw):
        if raw[index] == "%":
            escaped.append(raw[index : index + 3].upper())
            index += 3
        else:
            escaped.append(raw[index])
            index += 1
    path = "".join(escaped)
    values = [audience, key_id, str(timestamp), nonce_text or nonce(0), method, path, str(len(names))]
    return (
        f"Cratis.AuthProxy.ForwardedIdentity.{version}\n"
        + "".join(frame(v) for v in values)
        + "".join(frame(n) + frame(headers[n]) for n in names)
    )


def envelope(key: bytes = VECTOR_KEY, **signing: Any) -> str:
    mac = hmac.new(key, canonical_text(**signing).encode(), hashlib.sha256).digest()
    encoded = base64.urlsafe_b64encode(mac).decode().rstrip("=")
    return (
        f"{signing.get('version', 'v1')}.{signing.get('key_id', 'k1')}.{signing.get('timestamp', VECTOR_TIME)}."
        f"{signing.get('nonce_text') or nonce(0)}.{encoded}"
    )


def request(
    headers: Mapping[str, str] | list[tuple[str, str]],
    *,
    signature: str | None,
    target: str = "/base/a%2fb?x=1",
    method: str = "POST",
) -> AuthenticationRequest:
    raw = list(headers.items()) if isinstance(headers, Mapping) else list(headers)
    if signature is not None:
        raw.append(("x-cratis-forwarded-identity-signature", signature))
    return AuthenticationRequest(
        headers={k.lower(): v for k, v in raw},
        cookies={},
        query={},
        path=target.split("?")[0],
        method=method,
        raw_headers=raw,
        raw_target=target,
    )


OPTIONS = ForwardedIdentityOptions("arc-test", [ForwardedIdentityKey("k1", base64.b64encode(VECTOR_KEY).decode())])


def verifier(now: int = VECTOR_TIME, replays: ForwardedIdentityReplayCache | None = None) -> Any:
    reasons: list[str] = []
    handler = SignedForwardedIdentityHandler(
        OPTIONS, now=lambda: now, replays=replays or ForwardedIdentityReplayCache(), report=reasons.append
    )
    handler.reasons = reasons  # type: ignore[attr-defined]
    return handler


async def verify(handler: Any, sent: AuthenticationRequest) -> AuthenticationResult:
    result: AuthenticationResult = await handler.authenticate(sent)
    return result


# -- the published vectors ----------------------------------------------------------------------------------------


async def test_the_published_v1_vector() -> None:
    signature = envelope()
    assert (
        signature
        == "v1.k1.1700000000.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA.jgVyScoemstnZgj25AE70omcBbrUuzl9bIoesbV_BHo"
    )
    assert (
        envelope(nonce_text=nonce(1))
        == "v1.k1.1700000000.AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE.ql7vBinbDwBTqcRq5op-eA4hyMWHf0LFh5MqPlG6qsI"
    )
    handler = verifier()
    result = await verify(handler, request(identity(), signature=signature))
    assert result.outcome == "authenticated"
    principal = result.principal
    assert (principal.id, principal.name, principal.identity_provider) == ("u", "n", "aad")
    assert principal.claim("urn:cratis:arc:identity:provider") == "aad"
    assert principal.claim("sub") == "u"
    assert result.rehearsal_proof is None


async def test_the_v1_vector_does_not_depend_on_header_order_name_case_escape_case_or_the_query() -> None:
    handler = verifier()
    reordered = [(name.upper(), value) for name, value in reversed(list(identity().items()))]
    signed = envelope(nonce_text=nonce(1))
    assert (await verify(handler, request(reordered, signature=signed, target="/base/a%2Fb?x=2"))).outcome == (
        "authenticated"
    )


async def test_the_published_v3_vector() -> None:
    documented = "\n".join(
        [
            "Cratis.AuthProxy.ForwardedIdentity.v3",
            "8:arc-test",
            "2:k1",
            "10:1700000000",
            "43:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            "4:POST",
            "11:/base/a%2Fb",
            "1:6",
            "41:x-cratis-availability-override-permission",
            "6:narrow",
            "31:x-cratis-availability-overrides",
            f"22:{VECTOR_OVERRIDES}",
            "18:x-cratis-rehearsal",
            "7:Staging",
            "21:x-ms-client-principal",
            f"112:{VECTOR_PRINCIPAL}",
            "24:x-ms-client-principal-id",
            "1:u",
            "26:x-ms-client-principal-name",
            "1:n",
            "",
        ]
    )
    headers = identity(**REHEARSAL)
    signature = envelope(version="v3", target="/base/a%2Fb", headers=headers)
    assert (
        signature
        == "v3.k1.1700000000.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA.sdCF7UST8_3nrcWko861IZSh0KWPNrCVyD8xTkJRD70"
    )
    parsed = parse_envelope(signature)
    captured = capture(list(headers.items()), None)
    assert parsed is not None and captured is not None
    canonical = canonicalize("POST", "/base/a%2Fb", captured, "arc-test", parsed)
    assert canonical is not None and canonical.data.decode() == documented
    result = await verify(verifier(), request(headers, signature=signature, target="/base/a%2Fb"))
    assert result.outcome == "authenticated"
    assert result.rehearsal_proof == ForwardedRehearsalProof("Staging", VECTOR_OVERRIDES, "narrow")


async def test_a_v3_proof_without_rehearsal_headers_proves_production() -> None:
    result = await verify(verifier(), request(identity(), signature=envelope(version="v3")))
    assert result.outcome == "authenticated"
    assert result.rehearsal_proof == ForwardedRehearsalProof()


async def test_a_v1_proof_does_not_cover_the_rehearsal_headers() -> None:
    # The rehearsal headers are left out of a v1 MAC, so they are never proven by it.
    result = await verify(verifier(), request(identity(**REHEARSAL), signature=envelope()))
    assert result.outcome == "authenticated"
    assert result.rehearsal_proof is None


# -- freshness and replay -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "offset, outcome", [(-30, "authenticated"), (-31, "failed"), (60, "authenticated"), (61, "failed")]
)
async def test_an_envelope_is_fresh_from_30_seconds_ahead_to_60_seconds_old(offset: int, outcome: str) -> None:
    result = await verify(verifier(VECTOR_TIME + offset), request(identity(), signature=envelope()))
    assert result.outcome == outcome


async def test_a_nonce_is_accepted_once() -> None:
    replays = ForwardedIdentityReplayCache()
    handler = verifier(replays=replays)
    assert (await verify(handler, request(identity(), signature=envelope()))).outcome == "authenticated"
    assert (await verify(handler, request(identity(), signature=envelope()))).outcome == "failed"
    assert handler.reasons == ["forwarded-identity-rejected"]
    later = verifier(VECTOR_TIME + 61, replays)
    assert (await verify(later, request(identity(), signature=envelope(timestamp=VECTOR_TIME + 61)))).outcome == (
        "authenticated"
    )


async def test_a_full_replay_cache_rejects() -> None:
    handler = verifier(replays=ForwardedIdentityReplayCache(capacity=1))
    assert (await verify(handler, request(identity(), signature=envelope()))).outcome == "authenticated"
    second = request(identity(), signature=envelope(nonce_text=nonce(1)))
    assert (await verify(handler, second)).outcome == "failed"


# -- rejections ---------------------------------------------------------------------------------------------------


async def test_a_request_without_a_forwarded_credential_is_anonymous() -> None:
    result = await verify(verifier(), request({"x-cratis-rehearsal": "Staging"}, signature=None))
    assert result.outcome == "anonymous"


def with_header(name: str, value: str) -> dict[str, str]:
    return {**identity(), name: value}


@pytest.mark.parametrize(
    "sent, reason",
    [
        (request(identity(), signature=None), "forwarded-identity-invalid-input"),
        (request(identity(), signature="v2.k1.1700000000.x.y"), "forwarded-identity-invalid-input"),
        (request(identity(), signature=envelope()[:-1] + "A"), "forwarded-identity-rejected"),
        (request(identity(), signature=envelope(key_id="k2")), "forwarded-identity-rejected"),
        (request(identity(), signature=envelope(key=bytes(32))), "forwarded-identity-rejected"),
        (request(with_header("x-ms-client-principal-name", "m"), signature=envelope()), "forwarded-identity-rejected"),
        (request(identity(), signature=envelope(), method="GET"), "forwarded-identity-rejected"),
        (request(identity(), signature=envelope(), target="/base/a/b"), "forwarded-identity-rejected"),
        (request(identity(), signature=envelope(), target="/base/a%2"), "forwarded-identity-invalid-input"),
        (request(identity(), signature=envelope(), target="base"), "forwarded-identity-invalid-input"),
        (request(identity(), signature=envelope(), method="post"), "forwarded-identity-invalid-input"),
        (
            request([*identity().items(), ("x-ms-client-principal-id", "u")], signature=envelope()),
            "forwarded-identity-invalid-input",
        ),
        (
            request({k: v for k, v in identity().items() if k != "x-ms-client-principal-name"}, signature=envelope()),
            "forwarded-identity-invalid-input",
        ),
        (
            request(with_header("x-cratis-tenant-id", "caf\u00e9"), signature=envelope()),
            "forwarded-identity-invalid-input",
        ),
    ],
)
async def test_tampered_or_malformed_credentials_are_rejected(sent: AuthenticationRequest, reason: str) -> None:
    handler = verifier()
    assert (await verify(handler, sent)).outcome == "failed"
    assert handler.reasons == [reason]


def principal_document(**fields: Any) -> str:
    document = {"identityProvider": "aad", "userId": "u", "userDetails": "n", "userRoles": [], "claims": [], **fields}
    return base64.b64encode(json.dumps(document).encode()).decode()


@pytest.mark.parametrize(
    "principal",
    [
        principal_document(userId="v"),
        principal_document(userId=" "),
        principal_document(userRoles=None),
        principal_document(claims=[{"typ": "", "val": "x"}]),
        principal_document(claims=[{"typ": "a", "val": None}]),
        principal_document(userDetails=None),
        base64.b64encode(b'{"userId":"u","USERID":"u","userDetails":"n","userRoles":[],"claims":[]}').decode(),
        "not base64!",
    ],
)
async def test_a_principal_that_is_not_well_formed_or_not_the_subject_is_rejected(principal: str) -> None:
    headers = identity(**{"x-ms-client-principal": principal})
    result = await verify(verifier(), request(headers, signature=envelope(headers=headers)))
    assert result.outcome == "failed"


# -- on-behalf forwards under the published vector material -------------------------------------------------------


def on_behalf_verifier(options: Any = None) -> Any:
    from cratis_arc.on_behalf import OnBehalfOfReplayCache

    from .test_on_behalf import OPTIONS as ON_BEHALF

    reasons: list[str] = []
    handler = SignedForwardedIdentityHandler(
        OPTIONS,
        now=lambda: VECTOR_TIME,
        replays=ForwardedIdentityReplayCache(),
        report=reasons.append,
        on_behalf_of=ON_BEHALF if options is None else options,
        on_behalf_replays=OnBehalfOfReplayCache(),
    )
    handler.reasons = reasons  # type: ignore[attr-defined]
    return handler


def on_behalf_headers(assertion: str | None = None, **claims: Any) -> dict[str, str]:
    """The published v1 vector's principal, acted for by a support person, with an assertion signed for its target."""
    from .test_on_behalf import client_principal, sign

    actor = client_principal("support-person-id", "support@example.com", ["support"])
    signed = {
        "iss": "https://authproxy.example.com",
        "aud": "https://app.example.com",
        "nbf": VECTOR_TIME,
        "exp": VECTOR_TIME + 60,
        "jti": secrets.token_hex(16),
        "purpose": "on-behalf-forward",
        "sub": "u",
        "act": {"sub": "support-person-id"},
        "principal_hash": base64.urlsafe_b64encode(hashlib.sha256(VECTOR_PRINCIPAL.encode()).digest())
        .decode()
        .rstrip("="),
        "actor_hash": base64.urlsafe_b64encode(hashlib.sha256(actor.encode()).digest()).decode().rstrip("="),
        "htm": "POST",
        "htu": "/base/a%2fb",
        **claims,
    }
    headers = identity(**{"x-cratis-on-behalf-actor": actor})
    headers["x-cratis-on-behalf-assertion"] = sign(signed) if assertion is None else assertion
    return {k: v for k, v in headers.items() if v}


async def test_an_on_behalf_forward_is_verified_under_the_published_vector() -> None:
    headers = on_behalf_headers()
    handler = on_behalf_verifier()
    result = await verify(handler, request(headers, signature=envelope(headers=headers)))
    assert result.outcome == "authenticated", handler.reasons
    principal = result.principal
    assert (principal.id, principal.name, principal.identity_provider) == ("u", "n", "aad")
    assert principal.actor is not None
    assert (principal.actor.id, principal.actor.name, principal.actor.roles) == (
        "support-person-id",
        "support@example.com",
        ("support",),
    )


async def test_an_actor_or_assertion_changed_after_signing_is_rejected() -> None:
    from .test_on_behalf import client_principal

    headers = on_behalf_headers()
    signature = envelope(headers=headers)
    for name, value in (
        ("x-cratis-on-behalf-actor", client_principal("someone-else", "x")),
        ("x-cratis-on-behalf-assertion", on_behalf_headers()["x-cratis-on-behalf-assertion"]),
    ):
        handler = on_behalf_verifier()
        result = await verify(handler, request({**headers, name: value}, signature=signature))
        assert result.outcome == "failed"
        assert handler.reasons == ["forwarded-identity-rejected"]


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param(lambda: on_behalf_headers(assertion="a.b.c"), id="an invalid assertion"),
        pytest.param(lambda: on_behalf_headers(assertion=""), id="no assertion"),
        pytest.param(lambda: on_behalf_headers(sub="someone"), id="an assertion for another user"),
        pytest.param(lambda: on_behalf_headers(htu="/base/a/b"), id="an assertion for another target"),
        pytest.param(
            lambda: {k: v for k, v in on_behalf_headers().items() if k != "x-cratis-on-behalf-actor"}, id="no actor"
        ),
        pytest.param(lambda: {**on_behalf_headers(), "x-cratis-on-behalf-other": "x"}, id="another on-behalf header"),
        pytest.param(
            lambda: {**on_behalf_headers(), "x-cratis-on-behalf-actor": base64.b64encode(b'{"userId":"x"}').decode()},
            id="an actor that is not a well-formed principal",
        ),
    ],
)
async def test_a_valid_envelope_with_an_invalid_or_missing_actor_or_assertion_is_rejected(headers: Any) -> None:
    sent = headers()
    handler = on_behalf_verifier()
    assert (await verify(handler, request(sent, signature=envelope(headers=sent)))).outcome == "failed"
    assert handler.reasons == ["forwarded-identity-invalid-actor"]


async def test_an_on_behalf_forward_without_on_behalf_forwarding_is_rejected() -> None:
    headers = on_behalf_headers()
    handler = verifier()
    assert (await verify(handler, request(headers, signature=envelope(headers=headers)))).outcome == "failed"
    assert handler.reasons == ["forwarded-identity-invalid-actor"]


def test_a_proven_on_behalf_session_runs_in_the_rehearsal_the_proof_carries() -> None:
    from .test_on_behalf import OPTIONS as ON_BEHALF

    arc = behind_authproxy()
    arc.options.on_behalf_of = ON_BEHALF
    now = int(time.time())
    with TestClient(arc.asgi()) as client:
        for rehearsal in ("Staging", None):
            covered = on_behalf_headers(nbf=now, exp=now + 60, htu=CALL)
            if rehearsal is not None:
                covered["x-cratis-rehearsal"] = rehearsal
            response = client.post(CALL, json={}, headers=signed("v3", **covered))
            assert response.status_code == 200, response.text
            assert response.json()["response"]["rehearsal"] == rehearsal
        # The session cannot add a rehearsal the proof does not carry.
        covered = on_behalf_headers(nbf=now, exp=now + 60, htu=CALL)
        unproven = client.post(CALL, json={}, headers={**signed("v1", **covered), "x-cratis-rehearsal": "Staging"})
        assert (unproven.status_code, unproven.json()) == (403, {"refusal": "not-proven"})


async def test_the_subject_may_be_rfc_8187_encoded() -> None:
    document = principal_document(userId="\u00e5se")
    headers = identity(**{"x-ms-client-principal": document, "x-ms-client-principal-id": "UTF-8''%C3%A5se"})
    result = await verify(verifier(), request(headers, signature=envelope(headers=headers)))
    assert result.outcome == "authenticated" and result.principal.id == "\u00e5se"


def test_header_values_and_paths_decode_like_arc_on_dotnet() -> None:
    assert decode_header_value("plain") == "plain"
    assert decode_header_value("utf-8''%c3%a5") == "\u00e5"
    assert decode_header_value("UTF-8''%C3") is None
    assert decode_header_value("UTF-8''%4") is None
    assert canonical_path("/a%2fb%c3?q=%zz") == "/a%2Fb%C3"
    assert canonical_path("/a#b") is None
    assert canonical_path("/a b") is None
    assert canonical_path("/caf\u00e9") is None


@pytest.mark.parametrize(
    "options",
    [
        ForwardedIdentityOptions("", OPTIONS.keys),
        ForwardedIdentityOptions("x" * 129, OPTIONS.keys),
        ForwardedIdentityOptions("arc-test", []),
        ForwardedIdentityOptions(
            "arc-test", [ForwardedIdentityKey(f"k{i}", OPTIONS.keys[0].secret_base64) for i in range(9)]
        ),
        ForwardedIdentityOptions("arc-test", [ForwardedIdentityKey("bad id", OPTIONS.keys[0].secret_base64)]),
        ForwardedIdentityOptions("arc-test", [*OPTIONS.keys, *OPTIONS.keys]),
        ForwardedIdentityOptions("arc-test", [ForwardedIdentityKey("k1", base64.b64encode(bytes(31)).decode())]),
        ForwardedIdentityOptions(
            "arc-test", [ForwardedIdentityKey("k1", base64.urlsafe_b64encode(bytes([0xFB, 0xFF] * 16)).decode())]
        ),
    ],
)
def test_the_configuration_must_be_valid(options: ForwardedIdentityOptions) -> None:
    with pytest.raises(InvalidForwardedIdentityConfiguration):
        SignedForwardedIdentityHandler(options)


# -- behind AuthProxy ---------------------------------------------------------------------------------------------

PACKAGE = "tests.rehearsals.fixtures"
CALL = "/api/partners/calling/call-partner"


def behind_authproxy(**switching: Any) -> Arc:
    arc = Arc(
        "Partners",
        packages=[PACKAGE],
        options=ArcOptions(segments_to_skip=3, forwarded_identity=OPTIONS, switching=SwitchingOptions(**switching)),
    ).with_rehearsal("Staging", authorize=lambda: True)
    arc.add_rehearsal_options(PartnerApiOptions, "PartnerApi")
    arc.add_per_rehearsal(PartnerClient, "PartnerApi", lambda section: PartnerClient(section.get("BaseUrl", "")))
    return arc


def signed(version: str = "v1", target: str = CALL, method: str = "POST", **extra: str) -> dict[str, str]:
    """Headers AuthProxy sends now, with a fresh nonce."""
    headers = identity(**extra)
    signature = envelope(
        version=version,
        method=method,
        timestamp=int(time.time()),
        nonce_text=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="),
        target=target,
        headers=headers,
    )
    return {**headers, "x-cratis-forwarded-identity-signature": signature}


def test_a_request_runs_in_the_rehearsal_a_v3_proof_covers() -> None:
    client = TestClient(behind_authproxy().asgi())
    response = client.post(CALL, json={}, headers=signed("v3", **{"x-cratis-rehearsal": "Staging"}))
    assert response.status_code == 200
    assert response.json()["response"]["rehearsal"] == "Staging"
    production = client.post(CALL, json={}, headers=signed("v3"))
    assert production.json()["response"]["rehearsal"] is None


def test_a_rehearsal_no_proof_covers_is_refused_as_not_proven() -> None:
    client = TestClient(behind_authproxy(allow_rehearsal_switching=True).asgi())
    unproven = client.post(CALL, json={}, headers={**signed("v1"), "x-cratis-rehearsal": "Staging"})
    assert (unproven.status_code, unproven.json()) == (403, {"refusal": "not-proven"})
    anonymous = client.post(CALL, json={}, headers={"x-cratis-rehearsal": "Staging"})
    assert (anonymous.status_code, anonymous.json()) == (403, {"refusal": "not-proven"})


def test_a_proven_rehearsal_that_is_not_declared_is_refused() -> None:
    client = TestClient(behind_authproxy().asgi())
    response = client.post(CALL, json={}, headers=signed("v3", **{"x-cratis-rehearsal": "Demo"}))
    assert (response.status_code, response.json()) == (403, {"refusal": "undeclared"})


def no_details() -> dict[str, str]:
    return {}


def test_overrides_apply_only_under_the_permission_a_proof_covers() -> None:
    arc = behind_authproxy()
    arc.set_identity_provider(no_details)
    client = TestClient(arc.asgi())
    proven = {"x-cratis-rehearsal": "Staging", "x-cratis-availability-overrides": VECTOR_OVERRIDES}
    narrow = client.get(
        "/.cratis/me",
        headers=signed("v3", "/.cratis/me", "GET", **proven, **{"x-cratis-availability-override-permission": "narrow"}),
    ).json()
    assert (narrow["rehearsal"], narrow["switching"]["overrides"]) == ("Staging", "narrow")
    unpermitted = client.get("/.cratis/me", headers=signed("v3", "/.cratis/me", "GET", **proven)).json()
    assert unpermitted["switching"]["overrides"] == "none"
    sent_by_caller = client.get(
        "/.cratis/me",
        headers={**signed("v1", "/.cratis/me", "GET"), "x-cratis-availability-override-permission": "widen"},
    ).json()
    assert (sent_by_caller["rehearsal"], sent_by_caller["switching"]["overrides"]) == (None, "none")


def test_a_credential_that_does_not_verify_is_not_authenticated() -> None:
    client = TestClient(behind_authproxy().asgi())
    headers = signed("v1")
    headers["x-ms-client-principal-name"] = "someone else"
    assert client.post(CALL, json={}, headers=headers).status_code == 401
    unsigned = client.post(CALL, json={}, headers=identity())
    assert unsigned.status_code == 401
