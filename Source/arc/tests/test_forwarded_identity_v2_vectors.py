# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Signed forwarded identity v2 against every case of the vectors Arc on .NET publishes
(Documentation/backend/csharp/asp-net-core/forwarded-identity-v2/forwarded-identity-v2-vectors.json)."""

import json
from pathlib import Path
from typing import Any

import pytest
from cratis_arc import Principal
from cratis_arc.forwarded_identity_v2 import (
    FORMAT,
    ForwardedBearerVerification,
    ForwardedIdentityPublicKey,
    ForwardedIdentityV2Headers,
    ForwardedIdentityV2Request,
    ForwardedIdentityV2Verifier,
    InvalidForwardedIdentityPublicKey,
    ProcessLocalForwardedIdentityNonceStore,
    canonicalize_v2,
)
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "forwarded-identity-v2-vectors.json").read_text("utf-8"))
CASES: list[dict[str, Any]] = FIXTURE["cases"]
KEYS = [
    ForwardedIdentityPublicKey(key_id, key["publicKeyPem"]) for key in FIXTURE["testKeys"] for key_id in key["keyIds"]
]
P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


class VectorNonceStore:
    """The case's simulated store availability in front of a replay store."""

    def __init__(self, inner: ProcessLocalForwardedIdentityNonceStore, available: bool, full: bool) -> None:
        self.inner, self.available, self.full = inner, available, full

    async def reserve(self, audience: str, key_id: str, nonce: str, timestamp: int, now: int) -> Any:
        if not self.available or self.full:
            return "unavailable"
        return await self.inner.reserve(audience, key_id, nonce, timestamp, now)


class VectorBearerVerifier:
    """The case's simulated, already completed bearer verification."""

    def __init__(self, result: dict[str, Any] | None) -> None:
        self.result = result
        self.calls = 0

    async def verify(self, kind: str, authorization: str) -> ForwardedBearerVerification | None:
        self.calls += 1
        result = self.result
        expected = "pat-verifier" if kind == "pat" else "oauth-verifier"
        if result is None or not result.get("accepted", True) or result["verifier"] != expected:
            return None
        account = result["accountKey"]
        principal = Principal(id="persisted-person", is_authenticated=True)
        return ForwardedBearerVerification(kind, account["issuer"], account["subject"], principal)  # type: ignore[arg-type]


def snapshot(case: dict[str, Any]) -> ForwardedIdentityV2Request:
    inputs = case["inputs"]
    headers = [(h["name"], h["value"]) for h in inputs["headers"]]
    headers.append((ForwardedIdentityV2Headers.SIGNATURE_HEADER, case["envelope"]))
    return ForwardedIdentityV2Request(
        inputs["method"], inputs["path"], tuple(headers), inputs["replaySensitive"], inputs["authenticatedTls"]
    )


def verifier_for(case: dict[str, Any], store: ProcessLocalForwardedIdentityNonceStore) -> ForwardedIdentityV2Verifier:
    inputs = case["inputs"]
    return ForwardedIdentityV2Verifier(
        inputs["aud"],
        inputs["realmIssuer"],
        KEYS,
        VectorNonceStore(store, inputs["storeAvailable"], inputs["storeFull"]),
        tenant_header=inputs["tenantHeader"],
        bearer_verifier=VectorBearerVerifier(inputs.get("verifiedBearer")),
        now=lambda: inputs["now"],
    )


def test_the_fixture_is_the_published_test_only_v2_fixture() -> None:
    assert FIXTURE["format"] == FORMAT
    assert "TEST ONLY" in FIXTURE["warning"].upper()
    assert len(CASES) == 220
    assert len({case["name"] for case in CASES}) == len(CASES)


def test_the_published_key_pairs_match() -> None:
    for key in FIXTURE["testKeys"]:
        private = serialization.load_pem_private_key(key["privateKeyPem"].encode(), password=None)
        public = serialization.load_pem_public_key(key["publicKeyPem"].encode())
        assert isinstance(private, ec.EllipticCurvePrivateKey) and isinstance(public, ec.EllipticCurvePublicKey)
        signature = private.sign(b"published-fixture-key-check", ec.ECDSA(hashes.SHA256()))
        public.verify(signature, b"published-fixture-key-check", ec.ECDSA(hashes.SHA256()))


async def test_every_published_vector() -> None:
    groups: dict[str, ProcessLocalForwardedIdentityNonceStore] = {}
    mismatches: list[str] = []
    matched = canonical = 0
    for case in CASES:
        store = ProcessLocalForwardedIdentityNonceStore()
        if case.get("replayGroup"):
            store = groups.setdefault(case["replayGroup"], store)
        result = await verifier_for(case, store).verify(snapshot(case))
        actual = (
            "accept" if result.rejection is None else "reject",
            result.rejection or "ok",
            result.caller_source,
        )
        expected = case["expected"]
        if actual != (expected["result"], expected["reason"], expected.get("callerSource")):
            mismatches.append(f"{case['name']}: expected {expected}; got {actual}")
        else:
            matched += 1
        if expected["result"] == "accept":
            inputs = case["inputs"]
            data = canonicalize_v2(inputs["aud"], inputs["tenantHeader"], snapshot(case), case["envelope"])
            if data != case["signingInput"].encode("utf-8"):
                mismatches.append(f"{case['name']}: canonical bytes differ")
            else:
                canonical += 1
    assert mismatches == []
    assert matched == 220
    assert canonical == sum(1 for case in CASES if case["expected"]["result"] == "accept")


def resigned(case: dict[str, Any], signature: bytes) -> dict[str, Any]:
    from base64 import urlsafe_b64encode

    parts = case["envelope"].split(".")
    parts[4] = urlsafe_b64encode(signature).decode().rstrip("=")
    return {**case, "envelope": ".".join(parts)}


def first_accepted() -> dict[str, Any]:
    return next(c for c in CASES if c["name"] == "valid-v2")


async def test_a_fresh_signature_from_an_independent_signer_verifies_in_low_s_and_high_s_form() -> None:
    case = first_accepted()
    key = serialization.load_pem_private_key(FIXTURE["testKeys"][0]["privateKeyPem"].encode(), password=None)
    assert isinstance(key, ec.EllipticCurvePrivateKey)
    r, s = decode_dss_signature(key.sign(case["signingInput"].encode(), ec.ECDSA(hashes.SHA256())))
    for value in (s, P256_ORDER - s):
        signed = resigned(case, r.to_bytes(32, "big") + value.to_bytes(32, "big"))
        result = await verifier_for(signed, ProcessLocalForwardedIdentityNonceStore()).verify(snapshot(signed))
        assert result.rejection is None
    der = encode_dss_signature(r, s)
    assert len(der) != 64


async def test_out_of_range_scalars_are_a_signature_refusal() -> None:
    case = first_accepted()
    for r, s in ((0, 1), (1, 0), (P256_ORDER, 1), (1, P256_ORDER)):
        signed = resigned(case, r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        result = await verifier_for(signed, ProcessLocalForwardedIdentityNonceStore()).verify(snapshot(signed))
        assert result.rejection == "signature"


@pytest.mark.parametrize(
    "pem",
    [
        "",
        FIXTURE["testKeys"][0]["privateKeyPem"],
        ec.generate_private_key(ec.SECP384R1())
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode(),
        "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n",
        FIXTURE["testKeys"][0]["publicKeyPem"] + FIXTURE["testKeys"][1]["publicKeyPem"],
    ],
    ids=["empty", "private", "p384", "malformed", "two-keys"],
)
def test_only_a_single_named_p256_public_key_is_accepted(pem: str) -> None:
    with pytest.raises(InvalidForwardedIdentityPublicKey):
        ForwardedIdentityV2Verifier(
            "example-api", "i", [ForwardedIdentityPublicKey("k1", pem)], ProcessLocalForwardedIdentityNonceStore()
        )


@pytest.mark.parametrize("key_id", ["", "k.1", "K" * 65])
def test_a_key_id_outside_the_grammar_is_refused(key_id: str) -> None:
    with pytest.raises(InvalidForwardedIdentityPublicKey):
        ForwardedIdentityV2Verifier(
            "example-api",
            "i",
            [ForwardedIdentityPublicKey(key_id, FIXTURE["testKeys"][0]["publicKeyPem"])],
            ProcessLocalForwardedIdentityNonceStore(),
        )


def test_a_duplicate_key_id_is_refused() -> None:
    pem = FIXTURE["testKeys"][0]["publicKeyPem"]
    with pytest.raises(InvalidForwardedIdentityPublicKey):
        ForwardedIdentityV2Verifier(
            "example-api",
            "i",
            [ForwardedIdentityPublicKey("k1", pem), ForwardedIdentityPublicKey("k1", pem)],
            ProcessLocalForwardedIdentityNonceStore(),
        )


@pytest.mark.parametrize(
    "name, included",
    [
        ("X-Cratis-Forwarded-Identity-Signature", True),
        ("x-ms-client-principal-anything", True),
        ("X-Cratis-On-Behalf-Context", True),
        ("x-cratis-credential-kind", True),
        ("X-CRATIS-FORWARDED-TOKEN-SHA256", True),
        ("x-example-tenant", True),
        ("x-cratis-rehearsal", False),
        ("authorization", False),
        ("cookie", False),
    ],
)
def test_the_public_header_set(name: str, included: bool) -> None:
    assert ForwardedIdentityV2Headers.includes(name, "X-Example-Tenant") is included
    assert ForwardedIdentityV2Headers.is_covered(ForwardedIdentityV2Headers.SIGNATURE_HEADER) is False


async def test_the_process_local_store_keeps_a_nonce_through_timestamp_plus_60_and_never_evicts() -> None:
    store = ProcessLocalForwardedIdentityNonceStore(capacity=2)
    assert await store.reserve("a", "k", "n1", 100, 100) == "reserved"
    assert await store.reserve("a", "k", "n1", 100, 160) == "replayed"
    assert await store.reserve("a", "k2", "n1", 100, 100) == "reserved"
    assert await store.reserve("a", "k", "n3", 100, 100) == "unavailable"
    assert await store.reserve("a", "k", "n1", 100, 161) == "reserved"
