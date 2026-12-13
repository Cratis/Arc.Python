# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Signed forwarded identity v2: verifying the ES256 envelope AuthProxy signs, exactly as Arc on .NET does.

AuthProxy signs the identity facts it forwards with an application-specific P-256 key and sends
``x-cratis-forwarded-identity-signature: v2.<kid>.<ts>.<nonce>.<sig>``. The signature covers the catalog audience, the
key id, the timestamp, the nonce, the method, the escaped path and every covered header: the ``v1`` set
(``x-ms-client-principal*``, ``x-cratis-on-behalf*``, the token, tenant and microservice headers and the configured
tenant header) plus the credential metadata headers of the v2 contract.

The verifier admits only the authenticated AuthProxy TLS hop (:mod:`cratis_arc.forwarded_identity_hop`), checks the
envelope, freshness, key and signature, then the principal, the credential metadata and a forwarded bearer, and finally
reserves the nonce in a replay store. Every failure is the same generic ``401``; the fixed reason is only logged.

A verified direct browser session becomes the persisted person the application's person directory names. A forwarded
bearer becomes the caller its own verifier builds. Every other credential kind is refused, as on .NET.

The v2 envelope does not cover the rehearsal headers, so it proves no rehearsal: they are decided for the verified
caller like on a host that is reached directly.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, runtime_checkable

from .authentication import AuthenticationRequest, AuthenticationResult
from .context import Claim, Principal
from .forwarded_identity_hop import (
    AUTHENTICATED,
    ForwardedIdentityClientCertificateOptions,
    admit_request,
)

if TYPE_CHECKING:
    from .forwarded_identity_hop import ForwardedIdentityHopLogging

__all__ = [
    "FORMAT",
    "ForwardedBearerVerification",
    "ForwardedBearerVerifier",
    "ForwardedIdentityNonceStore",
    "ForwardedIdentityNonceStoreNotConfigured",
    "ForwardedIdentityPublicKey",
    "ForwardedIdentityV2Context",
    "ForwardedIdentityV2Headers",
    "ForwardedIdentityV2Options",
    "ForwardedIdentityV2Request",
    "ForwardedIdentityV2Verification",
    "ForwardedIdentityV2Verifier",
    "InvalidForwardedIdentityPublicKey",
    "InvalidForwardedIdentityV2Configuration",
    "CallerPersonDirectory",
    "ProcessLocalForwardedIdentityNonceStore",
    "SignedForwardedIdentityV2Handler",
    "VerifiedCaller",
    "canonicalize_v2",
    "verified_caller_of",
]

logger = logging.getLogger("cratis_arc.authentication")

FORMAT: Final = "Cratis.AuthProxy.ForwardedIdentity.v2"
"""The domain separator, the first line of the signed bytes."""

NonceReservation = Literal["reserved", "replayed", "unavailable"]
"""The outcome of reserving a nonce: a new reservation, a nonce already live, or a store that cannot reserve safely."""

BearerVerifierKind = Literal["pat", "oauth"]
"""Which verifier a forwarded bearer goes to: the local personal access token verifier or the OAuth verifier."""

# The fixed, safe-to-log refusal reasons, the reasons of the published vectors.
REJECTION_FORMAT: Final = "format"
REJECTION_VERSION: Final = "version"
REJECTION_FRESHNESS: Final = "freshness"
REJECTION_KEY: Final = "key"
REJECTION_REQUEST: Final = "request"
REJECTION_HEADERS: Final = "headers"
REJECTION_BOUNDS: Final = "bounds"
REJECTION_SIGNATURE: Final = "signature"
REJECTION_IDENTITY: Final = "identity"
REJECTION_METADATA: Final = "metadata"
REJECTION_CREDENTIAL: Final = "credential"
REJECTION_STORE: Final = "store"
REJECTION_REPLAY: Final = "replay"
REJECTION_HOP: Final = "hop"

# Refusals after a complete verification, when no caller can be built.
REFUSAL_UNSUPPORTED_PROFILE: Final = "unsupported-profile"
REFUSAL_TENANT_MISMATCH: Final = "tenant-mismatch"
REFUSAL_MISSING_PERSON: Final = "missing-required-field"

PAST_SECONDS = 60
FUTURE_SECONDS = 30
MAXIMUM_CANONICAL_BYTES = 32_768
MAXIMUM_COVERED_HEADERS = 64
MAXIMUM_HEADER_LENGTH = 32_768
_MAXIMUM_INT64 = 9_223_372_036_854_775_807
_MINIMUM_INT64 = -9_223_372_036_854_775_808
_P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

_TOKEN_CHARACTERS = "!#$%&'*+-.^_`|~"
_KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+")
_UNSIGNED = re.compile(r"0|[1-9][0-9]{0,18}")
_NUMERIC_DATE = re.compile(r"-?(?:0|[1-9][0-9]{0,18})")
_SUBJECT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_PAT_NAMESPACE = re.compile(r"[a-z0-9-]+_pat_", re.IGNORECASE)
_HEX = "0123456789abcdefABCDEF"
_AUTHORIZATION = "authorization"


class _Rejected(Exception):
    """Carries a fixed refusal reason between the verification stages; never a request value."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ForwardedIdentityV2Headers:
    """The header names that belong to signed forwarded identity v2, matched without regard to case.

    An application that accepts another credential on selected endpoints refuses forwarded identity there with
    :meth:`includes`, without repeating the names.
    """

    SIGNATURE_HEADER: Final = "x-cratis-forwarded-identity-signature"
    """The header carrying the v2 signature."""
    PRINCIPAL_HEADER_PREFIX: Final = "x-ms-client-principal"
    """Every header starting with it is covered."""
    ON_BEHALF_OF_HEADER_PREFIX: Final = "x-cratis-on-behalf"
    """Every header starting with it is covered."""
    COVERED_HEADERS: Final = frozenset(
        {
            "x-cratis-token-client-id",
            "x-cratis-token-scope",
            "x-cratis-tenant-id",
            "tenant-id",
            "x-cratis-microservice",
            "service-id",
            "x-cratis-credential-kind",
            "x-cratis-credential-id",
            "x-cratis-issuer",
            "x-cratis-subject",
            "x-cratis-idp",
            "x-cratis-auth-time",
            "x-cratis-acr",
            "x-cratis-amr",
            "x-cratis-act",
            "x-cratis-grant-id",
            "x-cratis-policy-epoch",
            "x-cratis-sender-binding",
            "x-cratis-forwarded-token-sha256",
        }
    )
    """The exact names of the covered headers, besides the two prefix families and the configured tenant header."""

    @staticmethod
    def includes(name: str, tenant_header: str | None = None) -> bool:
        """Whether a header is the signature header or one the signature covers (with the configured tenant header)."""
        return name.lower() == ForwardedIdentityV2Headers.SIGNATURE_HEADER or ForwardedIdentityV2Headers.is_covered(
            name, tenant_header
        )

    @staticmethod
    def is_covered(name: str, tenant_header: str | None = None) -> bool:
        """Whether the signature covers a header; never the signature header itself."""
        lower = name.lower()
        return lower != ForwardedIdentityV2Headers.SIGNATURE_HEADER and (
            lower.startswith(ForwardedIdentityV2Headers.PRINCIPAL_HEADER_PREFIX)
            or lower.startswith(ForwardedIdentityV2Headers.ON_BEHALF_OF_HEADER_PREFIX)
            or lower in ForwardedIdentityV2Headers.COVERED_HEADERS
            or (tenant_header is not None and lower == tenant_header.lower())
        )


class InvalidForwardedIdentityPublicKey(ValueError):
    """A configured verification key is not a named P-256 public key."""

    def __init__(self, key_id: str, reason: str) -> None:
        super().__init__(f"Invalid forwarded identity public key '{key_id}': {reason}")


class InvalidForwardedIdentityV2Configuration(ValueError):
    """The signed forwarded identity v2 options cannot verify any request."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"The signed forwarded identity v2 configuration is not valid: {reason}")


class ForwardedIdentityNonceStoreNotConfigured(InvalidForwardedIdentityV2Configuration):
    """Signed forwarded identity v2 has no explicitly chosen replay store."""

    def __init__(self) -> None:
        super().__init__("it requires an explicitly chosen nonce store")


@dataclass(frozen=True)
class ForwardedIdentityPublicKey:
    """A public key AuthProxy's signing key pairs with.

    Args:
        key_id: Exact, 1 to 64 of ``A-Z``, ``a-z``, ``0-9``, ``_`` and ``-``; the envelope names it.
        public_key_pem: The P-256 public key, ``-----BEGIN PUBLIC KEY-----`` PEM. Never a private key.
    """

    key_id: str
    public_key_pem: str = field(repr=False)


class _PublicKey:
    """A validated P-256 public key that verifies fixed-width ``r || s`` signatures, low-S or high-S."""

    def __init__(self, key: Any) -> None:
        self._key = key

    @staticmethod
    def from_pem(key_id: str, pem: str) -> _PublicKey:
        if (
            not isinstance(key_id, str)
            or not _KEY_ID.fullmatch(key_id)
            or not isinstance(pem, str)
            or not pem.strip()
            or "PRIVATE KEY" in pem
        ):
            raise InvalidForwardedIdentityPublicKey(str(key_id), "A named P-256 public key is required.")
        try:
            from cryptography.hazmat.primitives.asymmetric import ec
            from cryptography.hazmat.primitives.serialization import load_pem_public_key
        except ImportError as error:  # pragma: no cover - the dev environment has it
            raise InvalidForwardedIdentityV2Configuration(
                "it needs the 'cryptography' package: install cratis-arc[forwarded-identity]"
            ) from error
        if pem.count("-----BEGIN ") != 1:
            raise InvalidForwardedIdentityPublicKey(key_id, "The public key PEM could not be imported.")
        try:
            key = load_pem_public_key(pem.encode("ascii"))
        except (ValueError, TypeError, UnicodeEncodeError) as error:
            raise InvalidForwardedIdentityPublicKey(key_id, "The public key PEM could not be imported.") from error
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise InvalidForwardedIdentityPublicKey(key_id, "A named P-256 public key is required.")
        return _PublicKey(key)

    def verify(self, data: bytes, signature: bytes) -> bool:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

        r = int.from_bytes(signature[:32], "big")
        s = int.from_bytes(signature[32:], "big")
        if len(signature) != 64 or not 1 <= r < _P256_ORDER or not 1 <= s < _P256_ORDER:
            return False
        try:
            self._key.verify(encode_dss_signature(r, s), data, ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            return False
        return True


@runtime_checkable
class ForwardedIdentityNonceStore(Protocol):
    """Atomically reserves nonces through the inclusive ``timestamp + 60`` boundary, shared by every replica.

    Return ``"reserved"`` for a new reservation, ``"replayed"`` for a nonce that is already live and ``"unavailable"``
    when the store cannot reserve safely (an outage or a full store); never evict a live reservation.
    """

    async def reserve(self, audience: str, key_id: str, nonce: str, timestamp: int, now: int) -> NonceReservation: ...


class ProcessLocalForwardedIdentityNonceStore:
    """A bounded single-process replay guarantee that never evicts live entries: for one process in development or a
    sample, never fleet-wide replay protection nor an automatic production fallback."""

    def __init__(self, capacity: int = 100_000) -> None:
        self.capacity = capacity
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str, str], int] = {}

    async def reserve(self, audience: str, key_id: str, nonce: str, timestamp: int, now: int) -> NonceReservation:
        with self._lock:
            if any(expiry < now for expiry in self._entries.values()):
                self._entries = {key: expiry for key, expiry in self._entries.items() if expiry >= now}
            key = (audience, key_id, nonce)
            if key in self._entries:
                return "replayed"
            if len(self._entries) >= self.capacity:
                return "unavailable"
            self._entries[key] = timestamp + PAST_SECONDS
            return "reserved"


@dataclass(frozen=True)
class ForwardedBearerVerification:
    """What a bearer's own verifier established.

    Args:
        kind: The verifier that verified it, ``"pat"`` or ``"oauth"``.
        issuer: The account issuer it verified.
        subject: The account subject it verified.
        principal: The caller the verifier builds; it becomes the request's principal.
    """

    kind: BearerVerifierKind
    issuer: str
    subject: str
    principal: Principal


@runtime_checkable
class ForwardedBearerVerifier(Protocol):
    """Verifies a forwarded bearer independently: the local personal access token verifier (``"pat"``) or the OAuth
    verifier (``"oauth"``). ``None`` (or raising) refuses it. Never log the authorization value."""

    async def verify(self, kind: BearerVerifierKind, authorization: str) -> ForwardedBearerVerification | None: ...


@runtime_checkable
class CallerPersonDirectory(Protocol):
    """Finds the persisted person of an account: the application's own person id, or ``None`` when the account has no
    persisted mapping. Never provisions people from forwarded headers."""

    async def find(self, issuer: str, subject: str) -> str | None: ...


@dataclass(frozen=True)
class ForwardedIdentityV2Options:
    """Verify AuthProxy's signed forwarded identity v2. Setting ``ArcOptions.forwarded_identity_v2`` turns it on.

    Args:
        resource: The resource indicator of the application, for example ``https://api.example.com``.
        audience: The catalog audience AuthProxy signs for it: 1 to 64 of ``a-z``, ``0-9`` and single ``-`` between
            them, starting with a letter. Never the resource URL.
        realm_issuer: The trusted realm issuer people's subjects belong to.
        public_keys: The public keys, several while keys rotate; key ids are exact and unique.
        nonce_store: Where nonces are reserved; required. :class:`ProcessLocalForwardedIdentityNonceStore` protects one
            process only.
        person_directory: Finds the persisted person of a verified account; required.
        tenant_header: The tenant header the signature covers besides the standard ones; the host's tenant header
            when ``None``.
        bearer_verifier: Verifies a bearer AuthProxy forwards with the envelope; without one a forwarded bearer is
            refused.
    """

    resource: str
    audience: str
    realm_issuer: str
    public_keys: Sequence[ForwardedIdentityPublicKey] = ()
    nonce_store: ForwardedIdentityNonceStore | None = None
    person_directory: CallerPersonDirectory | None = None
    tenant_header: str | None = None
    bearer_verifier: ForwardedBearerVerifier | None = None


@dataclass(frozen=True)
class _Settings:
    audience: str
    resource: str
    realm_issuer: str
    tenant_header: str | None
    keys: Mapping[str, _PublicKey]


def _settings(options: ForwardedIdentityV2Options, tenant_header: str | None) -> _Settings:
    if not isinstance(options.realm_issuer, str) or not options.realm_issuer.strip():
        raise InvalidForwardedIdentityV2Configuration("it requires a realm issuer")
    if not isinstance(options.resource, str) or not options.resource.strip():
        raise InvalidForwardedIdentityV2Configuration("it requires a resource")
    try:
        _check_audience(options.audience if isinstance(options.audience, str) else "")
    except _Rejected as error:
        raise InvalidForwardedIdentityV2Configuration(
            "the audience must be 1 to 64 of a-z, 0-9 and single - between them, starting with a letter"
        ) from error
    keys: dict[str, _PublicKey] = {}
    for key in options.public_keys or ():
        if key.key_id in keys:
            raise InvalidForwardedIdentityPublicKey(key.key_id, "The key identifier is configured more than once.")
        keys[key.key_id] = _PublicKey.from_pem(key.key_id, key.public_key_pem)
    if not keys:
        raise InvalidForwardedIdentityV2Configuration("it requires public keys")
    if options.nonce_store is None:
        raise ForwardedIdentityNonceStoreNotConfigured()
    if options.person_directory is None:
        raise InvalidForwardedIdentityV2Configuration("it requires a person directory")
    header = options.tenant_header if options.tenant_header is not None else tenant_header
    header = header.strip().lower() if header and header.strip() else None
    return _Settings(options.audience, options.resource, options.realm_issuer, header, keys)


@dataclass(frozen=True)
class ForwardedIdentityV2Request:
    """An immutable snapshot of what the verifier reads; never log its values.

    Args:
        method: The raw method.
        raw_target: The raw origin-form target, still escaped.
        headers: Every header occurrence the verifier reads, names as sent.
        replay_sensitive: Whether the nonce must be reserved.
        authenticated_hop: Whether the immediate TLS peer was admitted.
    """

    method: str
    raw_target: str
    headers: tuple[tuple[str, str], ...]
    replay_sensitive: bool = True
    authenticated_hop: bool = False

    @staticmethod
    def capture(
        method: str,
        raw_target: str | None,
        raw_headers: Sequence[tuple[str, str]],
        tenant_header: str | None,
        authenticated_hop: bool,
    ) -> ForwardedIdentityV2Request | None:
        """The bounded snapshot of a request: the covered headers, the signature and ``Authorization``, each with
        exactly one value. ``None`` when a header repeats, too many are sent or a value is too large."""
        if raw_target is None:
            return None
        values: dict[str, list[tuple[str, str]]] = {}
        for name, value in raw_headers:
            lower = name.lower()
            if lower == _AUTHORIZATION or ForwardedIdentityV2Headers.includes(lower, tenant_header):
                values.setdefault(lower, []).append((name, value))
                if len(values) > 66:
                    return None
        headers: list[tuple[str, str]] = []
        for sent in values.values():
            if len(sent) != 1 or len(sent[0][0]) > MAXIMUM_HEADER_LENGTH or len(sent[0][1]) > MAXIMUM_HEADER_LENGTH:
                return None
            headers.append(sent[0])
        return ForwardedIdentityV2Request(method, raw_target, tuple(headers), True, authenticated_hop)


@dataclass(frozen=True)
class _Envelope:
    parts: tuple[str, ...]
    key_id: str
    timestamp: int
    signature: bytes = field(repr=False)


def _decode_url(value: str, size: int) -> bytes:
    """One canonical, unpadded, fixed-size base64url value."""
    if not _BASE64URL.fullmatch(value) or len(value) != (size * 8 + 5) // 6:
        raise _Rejected(REJECTION_FORMAT)
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError) as error:
        raise _Rejected(REJECTION_FORMAT) from error
    if len(decoded) != size or base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=") != value:
        raise _Rejected(REJECTION_FORMAT)
    return decoded


def _unsigned(value: str) -> int | None:
    """Canonical unsigned decimal text within a signed 64-bit integer."""
    if not _UNSIGNED.fullmatch(value):
        return None
    number = int(value)
    return number if number <= _MAXIMUM_INT64 else None


def _parse_envelope(text: str) -> _Envelope:
    if not 1 <= len(text) <= 256 or any(ord(c) <= 32 or ord(c) >= 127 for c in text):
        raise _Rejected(REJECTION_FORMAT)
    parts = tuple(text.split("."))
    if len(parts) != 5:
        raise _Rejected(REJECTION_FORMAT)
    if parts[0] != "v2":
        raise _Rejected(REJECTION_VERSION)
    timestamp = _unsigned(parts[2])
    if not _KEY_ID.fullmatch(parts[1]) or timestamp is None:
        raise _Rejected(REJECTION_FORMAT)
    _decode_url(parts[3], 16)
    return _Envelope(parts, parts[1], timestamp, _decode_url(parts[4], 64))


def _check_audience(audience: str) -> None:
    if (
        not 1 <= len(audience) <= 64
        or not "a" <= audience[0] <= "z"
        or any(not ("a" <= c <= "z" or "0" <= c <= "9" or c == "-") for c in audience)
        or any(not segment for segment in audience.split("-"))
    ):
        raise _Rejected(REJECTION_REQUEST)


def _is_token(text: str) -> bool:
    return bool(text) and all(
        ("A" <= c <= "Z") or ("a" <= c <= "z") or ("0" <= c <= "9") or c in _TOKEN_CHARACTERS for c in text
    )


def _canonical_path(target: str) -> str:
    if not target.startswith("/") or any(ord(c) < 33 or ord(c) > 126 or c == "#" for c in target):
        raise _Rejected(REJECTION_REQUEST)
    path = list(target.split("?", 1)[0])
    index = 0
    while index < len(path):
        if path[index] == "%":
            if index + 2 >= len(path) or path[index + 1] not in _HEX or path[index + 2] not in _HEX:
                raise _Rejected(REJECTION_REQUEST)
            path[index + 1] = path[index + 1].upper()
            path[index + 2] = path[index + 2].upper()
            index += 2
        index += 1
    return "".join(path)


def _covered_headers(request: ForwardedIdentityV2Request, tenant_header: str | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    for name, value in request.headers:
        if not ForwardedIdentityV2Headers.is_covered(name, tenant_header):
            continue
        if not _is_token(name):
            raise _Rejected(REJECTION_HEADERS)
        lower = name.lower()
        trimmed = value.strip(" \t")
        if any(ord(c) < 32 or ord(c) > 126 for c in trimmed) or lower in headers:
            raise _Rejected(REJECTION_HEADERS)
        headers[lower] = trimmed
    if len(headers) > MAXIMUM_COVERED_HEADERS:
        raise _Rejected(REJECTION_BOUNDS)
    for required in ("x-ms-client-principal", "x-ms-client-principal-id", "x-ms-client-principal-name"):
        if not headers.get(required):
            raise _Rejected(REJECTION_HEADERS)
    return dict(sorted(headers.items()))


def _canonicalize(
    audience: str, tenant_header: str | None, request: ForwardedIdentityV2Request, parts: Sequence[str]
) -> tuple[bytes, dict[str, str]]:
    _check_audience(audience)
    if not _is_token(request.method) or any("a" <= c <= "z" for c in request.method):
        raise _Rejected(REJECTION_REQUEST)
    path = _canonical_path(request.raw_target)
    headers = _covered_headers(request, tenant_header)
    data = bytearray(f"{FORMAT}\n".encode())

    def frame(value: str) -> None:
        encoded = value.encode("utf-8")
        data.extend(f"{len(encoded)}:".encode("ascii"))
        data.extend(encoded)
        data.append(10)
        if len(data) > MAXIMUM_CANONICAL_BYTES:
            raise _Rejected(REJECTION_BOUNDS)

    for value in (audience, parts[1], parts[2], parts[3], request.method, path, str(len(headers))):
        frame(value)
    for name, value in headers.items():
        frame(name)
        frame(value)
    return bytes(data), headers


def canonicalize_v2(
    audience: str, tenant_header: str | None, request: ForwardedIdentityV2Request, envelope: str
) -> bytes | None:
    """The bytes a v2 envelope signs for a request, or ``None`` when the request cannot be canonicalized."""
    try:
        return _canonicalize(audience, tenant_header, request, envelope.split("."))[0]
    except _Rejected:
        return None


class _JsonObject(dict[str, Any]):
    """A JSON object that remembers every property as sent, duplicates included; lookups see the last one."""

    def __init__(self, pairs: list[tuple[str, Any]]) -> None:
        super().__init__(pairs)
        self.names = [name for name, _ in pairs]


def _refuse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _decode_base64(value: str) -> bytes:
    """Standard base64, as .NET's ``Convert.FromBase64String`` reads it: spaces are ignored, padding is required."""
    compact = value.replace(" ", "")
    if len(compact) % 4:
        raise ValueError("incorrect padding")
    return base64.b64decode(compact, validate=True)


def _decode_json(value: str) -> Any:
    text = _decode_base64(value).decode("utf-8")
    return json.loads(text, object_pairs_hook=_JsonObject, parse_constant=_refuse_constant)


def _is_blank(value: Any) -> bool:
    return not isinstance(value, str) or not value.strip()


def _string_field(element: Any, name: str) -> bool:
    return isinstance(element, dict) and name in element and not _is_blank(element[name])


def _decode_subject(value: str) -> str:
    if value[:7].lower() != "utf-8''":
        return value
    octets = bytearray()
    index = 7
    while index < len(value):
        if value[index] != "%":
            octets.append(ord(value[index]))
            index += 1
            continue
        if index + 2 >= len(value) or value[index + 1] not in _HEX or value[index + 2] not in _HEX:
            raise _Rejected(REJECTION_IDENTITY)
        octets.append(int(value[index + 1 : index + 3], 16))
        index += 3
    return octets.decode("utf-8")


def _validate_principal(headers: Mapping[str, str]) -> None:
    """The principal's shape and its signed subject binding, after the signature verified."""
    try:
        root = json.loads(
            _decode_base64(headers["x-ms-client-principal"]).decode("utf-8"),
            object_pairs_hook=_JsonObject,
            parse_constant=_refuse_constant,
        )
        if not isinstance(root, dict):
            raise _Rejected(REJECTION_IDENTITY)
        subject = root.get("userId")
        roles = root.get("userRoles")
        claims = root.get("claims")
        if _is_blank(subject):
            raise _Rejected(REJECTION_IDENTITY)
        if not isinstance(roles, list) or any(_is_blank(role) for role in roles):
            raise _Rejected(REJECTION_IDENTITY)
        if not isinstance(claims, list) or any(
            not isinstance(c, dict) or _is_blank(c.get("typ")) or not isinstance(c.get("val"), str) for c in claims
        ):
            raise _Rejected(REJECTION_IDENTITY)
        identifier = _decode_subject(headers["x-ms-client-principal-id"])
        if identifier != subject:
            raise _Rejected(REJECTION_IDENTITY)
        service = headers.get("x-cratis-credential-kind") in ("machine-principal", "workload")
        if not service and not _SUBJECT.fullmatch(identifier):
            raise _Rejected(REJECTION_IDENTITY)
        explicit = headers.get("x-cratis-subject")
        if not service and explicit and explicit != identifier:
            raise _Rejected(REJECTION_IDENTITY)
    except (ValueError, binascii.Error, UnicodeError, RecursionError) as error:
        raise _Rejected(REJECTION_IDENTITY) from error


_CREDENTIAL_KINDS = {
    "browser-session": "BrowserSession",
    "oauth-grant": "OAuthGrant",
    "pat": "PersonalAccessToken",
    "on-behalf-session": "OnBehalfSession",
    "machine-principal": "MachinePrincipal",
    "workload": "Workload",
}
_PERSON_FIELDS = (
    "x-cratis-issuer",
    "x-cratis-subject",
    "x-cratis-idp",
    "x-cratis-auth-time",
    "x-cratis-acr",
    "x-cratis-amr",
    "x-cratis-act",
)
_NON_EMPTY_FIELDS = (
    "x-cratis-idp",
    "x-cratis-auth-time",
    "x-cratis-acr",
    "x-cratis-amr",
    "x-cratis-act",
    "x-cratis-grant-id",
    "x-cratis-policy-epoch",
)


@dataclass(frozen=True)
class ForwardedIdentityV2Context:
    """The validated, signed credential metadata of a request: not claims, nor permissions.

    ``credential_kind`` is the wire value (``browser-session``, ``oauth-grant``, ``pat``, ``on-behalf-session``,
    ``machine-principal`` or ``workload``). ``actor`` is the current actor's ``(iss, sub)``; ``sender_binding`` the
    verified DPoP ``(jkt, jti)``, or ``None`` for ``none``. ``tenant_targets`` are the signed tenant header values, the
    canonical one first.
    """

    credential_kind: str
    credential_id: str
    issuer: str | None
    subject: str | None
    idp: str | None
    auth_time: int | None
    acr: str | None
    amr: tuple[str, ...] | None
    actor: tuple[str, str] | None
    grant_id: str | None
    policy_epoch: int | None
    sender_binding: tuple[str, str] | None
    forwarded_token_hash: str | None
    tenant_targets: tuple[str, ...]
    token_scope: str | None
    token_client_id: str | None

    @property
    def is_service(self) -> bool:
        return self.credential_kind in ("machine-principal", "workload")


def _required(headers: Mapping[str, str], name: str) -> str:
    value = headers.get(name)
    if not value:
        raise _Rejected(REJECTION_METADATA)
    return value


def _check_actor(actor: Any, depth: int) -> None:
    if (
        depth > 8
        or not isinstance(actor, _JsonObject)
        or not _string_field(actor, "iss")
        or not _string_field(actor, "sub")
        or any(name not in ("iss", "sub", "act") for name in actor.names)
    ):
        raise _Rejected(REJECTION_METADATA)
    if "act" in actor:
        _check_actor(actor["act"], depth + 1)


def _read_context(
    headers: Mapping[str, str], realm_issuer: str, tenant_header: str | None
) -> ForwardedIdentityV2Context:
    """The credential metadata, validated only after the signature and the principal verified."""
    try:
        kind = _required(headers, "x-cratis-credential-kind")
        if kind not in _CREDENTIAL_KINDS:
            raise _Rejected(REJECTION_METADATA)
        credential_id = _required(headers, "x-cratis-credential-id")
        service = kind in ("machine-principal", "workload")
        if service:
            if any(name in headers for name in _PERSON_FIELDS):
                raise _Rejected(REJECTION_METADATA)
        else:
            if _required(headers, "x-cratis-issuer") != realm_issuer:
                raise _Rejected(REJECTION_METADATA)
            _required(headers, "x-cratis-subject")
            _required(headers, "x-cratis-idp")
            auth_time = _required(headers, "x-cratis-auth-time")
            if not _NUMERIC_DATE.fullmatch(auth_time) or auth_time == "-0":
                raise _Rejected(REJECTION_METADATA)
            if not _MINIMUM_INT64 <= int(auth_time) <= _MAXIMUM_INT64:
                raise _Rejected(REJECTION_METADATA)
            _required(headers, "x-cratis-acr")
        for name in _NON_EMPTY_FIELDS:
            if name in headers and not headers[name]:
                raise _Rejected(REJECTION_METADATA)
        epoch_text = headers.get("x-cratis-policy-epoch")
        epoch = _unsigned(epoch_text) if epoch_text is not None else None
        if epoch_text is not None and epoch is None:
            raise _Rejected(REJECTION_METADATA)
        methods: tuple[str, ...] | None = None
        if "x-cratis-amr" in headers:
            read = _decode_json(headers["x-cratis-amr"])
            if not isinstance(read, list) or any(_is_blank(m) for m in read):
                raise _Rejected(REJECTION_METADATA)
            methods = tuple(read)
        if kind == "on-behalf-session":
            _required(headers, "x-cratis-act")
        actor: tuple[str, str] | None = None
        if "x-cratis-act" in headers:
            document = _decode_json(headers["x-cratis-act"])
            _check_actor(document, 0)
            _required(headers, "x-cratis-grant-id")
            actor = (document["iss"], document["sub"])
        binding = _read_binding(_required(headers, "x-cratis-sender-binding"))
        targets = [
            headers[name]
            for name in dict.fromkeys(n for n in ("x-cratis-tenant-id", "tenant-id", tenant_header) if n is not None)
            if name in headers
        ]
        return ForwardedIdentityV2Context(
            credential_kind=kind,
            credential_id=credential_id,
            issuer=headers.get("x-cratis-issuer"),
            subject=headers.get("x-cratis-subject"),
            idp=headers.get("x-cratis-idp"),
            auth_time=None if service else int(headers["x-cratis-auth-time"]),
            acr=headers.get("x-cratis-acr"),
            amr=methods,
            actor=actor,
            grant_id=headers.get("x-cratis-grant-id"),
            policy_epoch=epoch,
            sender_binding=binding,
            forwarded_token_hash=headers.get("x-cratis-forwarded-token-sha256"),
            tenant_targets=tuple(targets),
            token_scope=headers.get("x-cratis-token-scope"),
            token_client_id=headers.get("x-cratis-token-client-id"),
        )
    except (ValueError, binascii.Error, UnicodeError, RecursionError) as error:
        raise _Rejected(REJECTION_METADATA) from error


def _read_binding(binding: str) -> tuple[str, str] | None:
    if binding == "none":
        return None
    evidence = _decode_json(binding)
    if (
        not isinstance(evidence, _JsonObject)
        or len(evidence.names) != 2
        or not _string_field(evidence, "jkt")
        or not _string_field(evidence, "jti")
    ):
        raise _Rejected(REJECTION_METADATA)
    try:
        _decode_url(evidence["jkt"], 32)
    except _Rejected as error:
        raise _Rejected(REJECTION_METADATA) from error
    return evidence["jkt"], evidence["jti"]


def _check_hash(token: str, expected_hash: str) -> None:
    unpadded = token.rstrip("=")
    if not unpadded or any(
        not (("A" <= c <= "Z") or ("a" <= c <= "z") or ("0" <= c <= "9") or c in "-._~+/") for c in unpadded
    ):
        raise _Rejected(REJECTION_CREDENTIAL)
    try:
        expected = _decode_url(expected_hash, 32)
    except _Rejected as error:
        raise _Rejected(REJECTION_CREDENTIAL) from error
    if not hmac.compare_digest(expected, hashlib.sha256(token.encode("utf-8")).digest()):
        raise _Rejected(REJECTION_CREDENTIAL)


async def _bind_bearer(
    request: ForwardedIdentityV2Request, context: ForwardedIdentityV2Context, verifier: ForwardedBearerVerifier | None
) -> ForwardedBearerVerification | None:
    """Binds the exact forwarded bearer to its signed hash and dispatches it to exactly one verifier."""
    authorization = [value for name, value in request.headers if name.lower() == _AUTHORIZATION]
    if not authorization:
        if context.forwarded_token_hash is not None:
            raise _Rejected(REJECTION_CREDENTIAL)
        return None
    value = authorization[0]
    if len(authorization) != 1 or context.forwarded_token_hash is None or value[:7].lower() != "bearer ":
        raise _Rejected(REJECTION_CREDENTIAL)
    token = value[7:]
    _check_hash(token, context.forwarded_token_hash)
    pat_namespace = _PAT_NAMESPACE.match(token) is not None
    if pat_namespace and context.credential_kind != "pat":
        raise _Rejected(REJECTION_CREDENTIAL)
    kind: BearerVerifierKind = "pat" if pat_namespace else "oauth"
    try:
        result = await verifier.verify(kind, value) if verifier is not None else None
    except Exception as error:  # noqa: BLE001 - a failing verifier refuses the bearer
        raise _Rejected(REJECTION_CREDENTIAL) from error
    if (
        result is None
        or result.kind != kind
        or not isinstance(result.principal, Principal)
        or (result.issuer, result.subject) != (context.issuer or "", context.subject or "")
    ):
        raise _Rejected(REJECTION_CREDENTIAL)
    return result


@dataclass(frozen=True)
class ForwardedIdentityV2Verification:
    """A complete verification (``context`` and, for a forwarded bearer, ``bearer``) or a fixed ``rejection``."""

    context: ForwardedIdentityV2Context | None = None
    bearer: ForwardedBearerVerification | None = None
    rejection: str | None = None

    @property
    def caller_source(self) -> str | None:
        """``pat-verifier`` or ``oauth-verifier`` when a forwarded bearer's verifier built the caller."""
        if self.bearer is None:
            return None
        return "pat-verifier" if self.bearer.kind == "pat" else "oauth-verifier"


class ForwardedIdentityV2Verifier:
    """Verifies the complete v2 contract before it reserves a nonce or returns facts.

    Args:
        audience: The catalog audience.
        realm_issuer: The trusted realm issuer.
        public_keys: The verification keys by key id.
        nonce_store: Where nonces are reserved.
        tenant_header: The configured tenant header the signature covers.
        bearer_verifier: Verifies forwarded bearers; ``None`` refuses them.
        now: The current time in Unix seconds; the system clock by default.
    """

    def __init__(
        self,
        audience: str,
        realm_issuer: str,
        public_keys: Sequence[ForwardedIdentityPublicKey],
        nonce_store: ForwardedIdentityNonceStore,
        *,
        tenant_header: str | None = None,
        bearer_verifier: ForwardedBearerVerifier | None = None,
        now: Callable[[], int] | None = None,
    ) -> None:
        self.audience = audience
        self.realm_issuer = realm_issuer
        self.tenant_header = tenant_header.lower() if tenant_header else None
        keys: dict[str, _PublicKey] = {}
        for key in public_keys:
            if key.key_id in keys:
                raise InvalidForwardedIdentityPublicKey(key.key_id, "The key identifier is configured more than once.")
            keys[key.key_id] = _PublicKey.from_pem(key.key_id, key.public_key_pem)
        self._keys = keys
        self._nonces = nonce_store
        self._bearers = bearer_verifier
        self._now = now or (lambda: int(time.time()))

    @classmethod
    def _from(
        cls,
        settings: _Settings,
        nonce_store: ForwardedIdentityNonceStore,
        bearer_verifier: ForwardedBearerVerifier | None,
        now: Callable[[], int] | None,
    ) -> ForwardedIdentityV2Verifier:
        verifier = cls.__new__(cls)
        verifier.audience = settings.audience
        verifier.realm_issuer = settings.realm_issuer
        verifier.tenant_header = settings.tenant_header
        verifier._keys = dict(settings.keys)
        verifier._nonces = nonce_store
        verifier._bearers = bearer_verifier
        verifier._now = now or (lambda: int(time.time()))
        return verifier

    async def verify(self, request: ForwardedIdentityV2Request) -> ForwardedIdentityV2Verification:
        if not request.authenticated_hop:
            return ForwardedIdentityV2Verification(rejection=REJECTION_HOP)
        try:
            envelope = self._read_envelope(request)
            now = self._now()
            if envelope.timestamp < now - PAST_SECONDS or envelope.timestamp > now + FUTURE_SECONDS:
                raise _Rejected(REJECTION_FRESHNESS)
            key = self._keys.get(envelope.key_id)
            if key is None:
                raise _Rejected(REJECTION_KEY)
            data, headers = _canonicalize(self.audience, self.tenant_header, request, envelope.parts)
            if not key.verify(data, envelope.signature):
                raise _Rejected(REJECTION_SIGNATURE)
            _validate_principal(headers)
            context = _read_context(headers, self.realm_issuer, self.tenant_header)
            bearer = await _bind_bearer(request, context, self._bearers)
            if request.replay_sensitive:
                await self._reserve(envelope, now)
            return ForwardedIdentityV2Verification(context, bearer)
        except _Rejected as rejected:
            return ForwardedIdentityV2Verification(rejection=rejected.reason)

    @staticmethod
    def _read_envelope(request: ForwardedIdentityV2Request) -> _Envelope:
        signatures = [v for n, v in request.headers if n.lower() == ForwardedIdentityV2Headers.SIGNATURE_HEADER]
        if len(signatures) != 1:
            raise _Rejected(REJECTION_FORMAT)
        return _parse_envelope(signatures[0])

    async def _reserve(self, envelope: _Envelope, now: int) -> None:
        try:
            reservation = await self._nonces.reserve(
                self.audience, envelope.key_id, envelope.parts[3], envelope.timestamp, now
            )
        except Exception as error:  # noqa: BLE001 - an unavailable store refuses, never dispatches
            raise _Rejected(REJECTION_STORE) from error
        if reservation == "replayed":
            raise _Rejected(REJECTION_REPLAY)
        if reservation != "reserved":
            raise _Rejected(REJECTION_STORE)


@dataclass(frozen=True)
class VerifiedCaller:
    """The verified facts of a signed v2 browser session; read them with :func:`verified_caller_of`.

    The scopes are a ceiling and the tenant a signed candidate, not authorization: the application still authorizes
    the person.
    """

    contract_version: str
    principal_kind: str
    credential_kind: str
    credential_id: str
    resource: str
    audience: str
    issuer: str
    subject: str
    person: str
    idp: str
    auth_time: int
    acr: str | None
    amr: tuple[str, ...] | None
    policy_epoch: int | None
    tenant: str | None
    scopes: frozenset[str]
    client_id: str | None
    sender_binding: tuple[str, str] | None


VERIFIED_CALLER_KEY: Final = "verifiedCaller"
"""Where the principal of a verified v2 browser session keeps its :class:`VerifiedCaller` (``Principal.raw``)."""


def verified_caller_of(principal: Principal) -> VerifiedCaller | None:
    """The verified caller behind a principal authenticated by signed forwarded identity v2, if any."""
    caller = principal.raw.get(VERIFIED_CALLER_KEY) if principal.raw else None
    return caller if isinstance(caller, VerifiedCaller) else None


def _scopes(value: str | None) -> frozenset[str] | None:
    tokens = value.split(" ") if value is not None else []
    scopes = frozenset(tokens)
    if len(scopes) != len(tokens) or any(
        not token or any(not 0x21 <= ord(c) <= 0x7E or c in '"\\' for c in token) for token in tokens
    ):
        return None
    return scopes


class SignedForwardedIdentityV2Handler:
    """The authentication handler that verifies signed forwarded identity v2.

    Arc puts it first when ``ArcOptions.forwarded_identity_v2`` is set. It is v2 only: a request carrying forwarded
    identity (a client principal, on-behalf or signature header) is authenticated by a valid v2 envelope over an
    admitted TLS hop or refused with the same generic ``401``; there is no ``v1`` or unsigned fallback. A request
    without forwarded identity is anonymous to it.

    Args:
        options: The audience, resource, realm issuer, keys, nonce store and person directory.
        tenant_header: The host's tenant header, used when the options name none.
        client_certificate: How the immediate TLS peer is admitted; v2 refuses every request without an admitted peer.
        now: The current time in Unix seconds; the system clock by default.
        report: Receives the fixed reason of every refusal; never a header value.
        hop_logging: Rate limits the warnings about refused hops; the process's by default.

    Raises:
        InvalidForwardedIdentityV2Configuration: The options cannot verify any request.
        InvalidForwardedIdentityPublicKey: A key is not a named P-256 public key.
    """

    def __init__(
        self,
        options: ForwardedIdentityV2Options,
        *,
        tenant_header: str | None = None,
        client_certificate: ForwardedIdentityClientCertificateOptions | None = None,
        now: Callable[[], int] | None = None,
        report: Callable[[str], None] | None = None,
        hop_logging: ForwardedIdentityHopLogging | None = None,
    ) -> None:
        self._settings = _settings(options, tenant_header)
        self._options = options
        self._client_certificate = client_certificate
        assert options.nonce_store is not None
        self._verifier = ForwardedIdentityV2Verifier._from(
            self._settings, options.nonce_store, options.bearer_verifier, now
        )
        self._report = report
        self._hop_logging = hop_logging

    @property
    def tenant_header(self) -> str | None:
        """The configured tenant header the signature covers."""
        return self._settings.tenant_header

    def _refuse(self, reason: str) -> AuthenticationResult:
        try:
            if self._report is not None:
                self._report(reason)
            else:
                logger.debug("Forwarded identity v2 refused: %s", reason)
        except Exception:  # noqa: BLE001 - a failing reporter never changes the outcome
            pass
        return AuthenticationResult.failed(f"forwarded-identity-v2-{reason}")

    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult:
        from .forwarded_identity_hop import carries_forwarded_identity

        raw = list(request.raw_headers) if request.raw_headers else list(request.headers.items())
        if not carries_forwarded_identity([name for name, _ in raw]):
            return AuthenticationResult.anonymous()
        if admit_request(request, self._client_certificate, self._hop_logging) != AUTHENTICATED:
            return self._refuse(REJECTION_HOP)
        signatures = [v for n, v in raw if n.lower() == ForwardedIdentityV2Headers.SIGNATURE_HEADER]
        if len(signatures) != 1:
            return self._refuse(REJECTION_FORMAT)
        if not signatures[0].startswith("v2."):
            return self._refuse(REJECTION_VERSION)
        snapshot = ForwardedIdentityV2Request.capture(
            request.method, request.raw_target, raw, self._settings.tenant_header, True
        )
        if snapshot is None:
            return self._refuse(REJECTION_HEADERS)
        result = await self._verifier.verify(snapshot)
        if result.rejection is not None:
            return self._refuse(result.rejection)
        if result.bearer is not None:
            return AuthenticationResult.authenticated(result.bearer.principal)
        context = result.context
        assert context is not None
        if context.credential_kind == "pat":
            return self._refuse(REJECTION_CREDENTIAL)
        if (
            context.credential_kind != "browser-session"
            or context.actor is not None
            or context.grant_id is not None
            or any(n.lower().startswith(ForwardedIdentityV2Headers.ON_BEHALF_OF_HEADER_PREFIX) for n, _ in raw)
        ):
            return self._refuse(REFUSAL_UNSUPPORTED_PROFILE)
        targets = context.tenant_targets
        if any(not t for t in targets) or len(set(targets)) > 1:
            return self._refuse(REFUSAL_TENANT_MISMATCH)
        scopes = _scopes(context.token_scope)
        if scopes is None or context.token_client_id == "":
            return self._refuse(REJECTION_METADATA)
        issuer, subject = context.issuer or "", context.subject or ""
        directory = self._options.person_directory
        assert directory is not None
        try:
            person = await directory.find(issuer, subject)
        except Exception:  # noqa: BLE001 - an unavailable directory refuses
            person = None
        if not person:
            return self._refuse(REFUSAL_MISSING_PERSON)
        caller = VerifiedCaller(
            contract_version="1",
            principal_kind="person",
            credential_kind=context.credential_kind,
            credential_id=context.credential_id,
            resource=self._settings.resource,
            audience=self._settings.audience,
            issuer=issuer,
            subject=subject,
            person=person,
            idp=context.idp or "",
            auth_time=context.auth_time or 0,
            acr=context.acr,
            amr=context.amr,
            policy_epoch=context.policy_epoch,
            tenant=targets[0] if targets else None,
            scopes=scopes,
            client_id=context.token_client_id,
            sender_binding=context.sender_binding,
        )
        return AuthenticationResult.authenticated(_principal(caller))


def _principal(caller: VerifiedCaller) -> Principal:
    """The principal of a verified caller, as .NET's verified caller identity: the person is the subject; roles come
    from the application (a roles provider or claims transformation), never from the forwarded legacy principal."""
    claims = [Claim("sub", caller.person)]
    if caller.tenant is not None:
        claims.append(Claim("cratis:tenant", caller.tenant))
    claims.append(Claim("cratis:credential_kind", _CREDENTIAL_KINDS[caller.credential_kind]))
    claims.append(Claim("cratis:credential_id", caller.credential_id))
    claims.extend(Claim("scope", scope) for scope in sorted(caller.scopes))
    return Principal(
        id=caller.person,
        name=caller.person,
        roles=(),
        claims=tuple(claims),
        is_authenticated=True,
        identity_provider=caller.idp,
        raw={VERIFIED_CALLER_KEY: caller},
    )
