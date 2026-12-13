# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Verifying the identity an ingress such as AuthProxy forwards and signs, exactly as Arc on .NET does.

AuthProxy forwards the caller as the ``x-ms-client-principal`` headers and signs them with an HMAC-SHA256 envelope in
``x-cratis-forwarded-identity-signature``: ``v1.<keyId>.<timestamp>.<nonce>.<mac>``. The MAC covers the audience, the
key id, the timestamp, the nonce, the method, the escaped path and every covered header. A ``v3`` envelope also covers
the rehearsal AuthProxy confirmed, the availability overrides and their permission, so only a ``v3`` proof lets a
request behind AuthProxy run in a rehearsal.

A request without a forwarded credential is anonymous to the verifier. One with a credential is authenticated by the
signature or not at all: there is no unsigned fallback. An on-behalf session, whose ``x-cratis-on-behalf-*`` headers
the envelope covers, must also carry an assertion that verifies (:mod:`cratis_arc.on_behalf`), or it is rejected.

With client-certificate admission required (:mod:`cratis_arc.forwarded_identity_hop`), a request from a connection
that is not admitted is anonymous to the verifier. The ES256 ``v2`` contract is :mod:`cratis_arc.forwarded_identity_v2`.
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
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

if TYPE_CHECKING:
    from .on_behalf import OnBehalfOfOptions, OnBehalfOfReplayCache

from .authentication import AuthenticationRequest, AuthenticationResult, principal_from_client_principal
from .forwarded_identity_hop import (
    AUTHENTICATED,
    NOT_REQUIRED,
    ForwardedIdentityClientCertificateOptions,
    admit_request,
)

__all__ = [
    "AVAILABILITY_OVERRIDES_HEADER",
    "AVAILABILITY_OVERRIDE_PERMISSION_HEADER",
    "COVERED_HEADERS",
    "ON_BEHALF_PREFIX",
    "PRINCIPAL_HEADER",
    "PRINCIPAL_ID_HEADER",
    "PRINCIPAL_NAME_HEADER",
    "REHEARSAL_HEADER",
    "SIGNATURE_HEADER",
    "CanonicalRequest",
    "ForwardedIdentityEnvelope",
    "ForwardedIdentityKey",
    "ForwardedIdentityOptions",
    "ForwardedIdentityReplayCache",
    "ForwardedRehearsalProof",
    "InvalidForwardedIdentityConfiguration",
    "SignedForwardedIdentityHandler",
    "canonical_path",
    "canonicalize",
    "decode_header_value",
    "parse_envelope",
]

logger = logging.getLogger("cratis_arc.authentication")

SIGNATURE_HEADER = "x-cratis-forwarded-identity-signature"
"""The envelope: ``v1.<kid>.<ts>.<nonce>.<mac>`` or ``v3.<kid>.<ts>.<nonce>.<mac>``."""
PRINCIPAL_HEADER = "x-ms-client-principal"
"""The base64 encoded client principal. Every header starting with it is covered."""
PRINCIPAL_ID_HEADER = "x-ms-client-principal-id"
"""The subject; equal to the principal's ``userId`` after RFC 8187 decoding."""
PRINCIPAL_NAME_HEADER = "x-ms-client-principal-name"
ON_BEHALF_PREFIX = "x-cratis-on-behalf"
"""Every header starting with it is covered; it marks an on-behalf forward."""
COVERED_HEADERS = (
    "x-cratis-token-client-id",
    "x-cratis-token-scope",
    "x-cratis-tenant-id",
    "tenant-id",
    "x-cratis-microservice",
    "service-id",
)
"""The other headers every version covers when present, besides the configured tenant header."""
REHEARSAL_HEADER = "x-cratis-rehearsal"
AVAILABILITY_OVERRIDES_HEADER = "x-cratis-availability-overrides"
AVAILABILITY_OVERRIDE_PERMISSION_HEADER = "x-cratis-availability-override-permission"
REHEARSAL_HEADERS = (REHEARSAL_HEADER, AVAILABILITY_OVERRIDES_HEADER, AVAILABILITY_OVERRIDE_PERMISSION_HEADER)
"""The headers a ``v3`` envelope covers as well, when present."""

CANONICAL_PREFIX = "Cratis.AuthProxy.ForwardedIdentity."
MAXIMUM_CANONICAL_LENGTH = 32_768
MAXIMUM_HEADER_LENGTH = 32_768
MAXIMUM_COVERED_HEADERS = 64
PAST_SECONDS = 60
FUTURE_SECONDS = 30
_MAXIMUM_TIMESTAMP = 9_223_372_036_854_775_807

_KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_PRINTABLE = re.compile(r"[\x20-\x7e]*")
_TIMESTAMP = re.compile(r"0|[1-9][0-9]{0,18}")
_BASE64URL = re.compile(r"[A-Za-z0-9_-]{43}")
_SECRET = re.compile(r"[A-Za-z0-9+/]{43}=")
_HEX = "0123456789abcdefABCDEF"

INVALID_INPUT = "forwarded-identity-invalid-input"
REJECTED = "forwarded-identity-rejected"
INVALID_ACTOR = "forwarded-identity-invalid-actor"


class InvalidForwardedIdentityConfiguration(ValueError):
    """The forwarded identity options are not valid."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"The forwarded identity configuration is not valid: {reason}")


@dataclass(frozen=True)
class ForwardedIdentityKey:
    """A key AuthProxy signs with.

    Args:
        key_id: 1 to 64 of ``A-Z``, ``a-z``, ``0-9``, ``_`` and ``-``; the envelope names it.
        secret_base64: Exactly 32 bytes, standard base64 encoded (44 characters).
    """

    key_id: str
    secret_base64: str = field(repr=False)


@dataclass(frozen=True)
class ForwardedIdentityOptions:
    """Verify the identity AuthProxy forwards and signs. Setting ``ArcOptions.forwarded_identity`` turns it on.

    Args:
        audience: The audience AuthProxy signs for this application: 1 to 128 printable ASCII characters.
        keys: 1 to 8 keys; several during a rotation.
    """

    audience: str
    keys: Sequence[ForwardedIdentityKey] = ()


@dataclass(frozen=True)
class _Configuration:
    audience: str
    keys: dict[str, bytes]


def _read_configuration(options: ForwardedIdentityOptions) -> _Configuration:
    audience = options.audience
    if (
        not isinstance(audience, str)
        or not audience.strip()
        or len(audience) > 128
        or not re.fullmatch(r"[\x20-\x7e]+", audience)
    ):
        raise InvalidForwardedIdentityConfiguration("the audience must be 1 to 128 printable ASCII characters")
    keys = list(options.keys or ())
    if not 1 <= len(keys) <= 8:
        raise InvalidForwardedIdentityConfiguration("configure 1 to 8 keys")
    secrets: dict[str, bytes] = {}
    for index, key in enumerate(keys):
        key_id = getattr(key, "key_id", None)
        if not isinstance(key_id, str) or not _KEY_ID.fullmatch(key_id):
            raise InvalidForwardedIdentityConfiguration(
                f"key {index} must have an id of 1 to 64 of A-Z, a-z, 0-9, _ and -"
            )
        if key_id in secrets:
            raise InvalidForwardedIdentityConfiguration(f"key {index} repeats the id of an earlier key")
        encoded = getattr(key, "secret_base64", None)
        secret = None
        if isinstance(encoded, str) and _SECRET.fullmatch(encoded):
            secret = base64.b64decode(encoded, validate=True)
        if secret is None or len(secret) != 32 or base64.b64encode(secret).decode("ascii") != encoded:
            raise InvalidForwardedIdentityConfiguration(
                f"the secret of key {index} must be exactly 32 bytes, standard base64 encoded"
            )
        secrets[key_id] = secret
    return _Configuration(audience, secrets)


@dataclass(frozen=True)
class ForwardedIdentityEnvelope:
    """A parsed ``x-cratis-forwarded-identity-signature`` value.

    ``version`` is ``v1`` (identity) or ``v3`` (identity, rehearsal, availability overrides and their permission).
    ``timestamp_text`` and ``nonce`` are kept exactly as sent; they are framed into the canonical bytes.
    """

    version: str
    key_id: str
    timestamp_text: str
    timestamp: int
    nonce: str
    mac: bytes = field(repr=False)

    @property
    def covers_rehearsal(self) -> bool:
        return self.version == "v3"


def _decode32(text: str) -> bytes | None:
    """The canonical unpadded base64url spelling of exactly 32 bytes, decoded."""
    if not _BASE64URL.fullmatch(text):
        return None
    decoded = base64.urlsafe_b64decode(text + "=")
    canonical = base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=")
    return decoded if len(decoded) == 32 and canonical == text else None


def parse_envelope(value: str | None) -> ForwardedIdentityEnvelope | None:
    """Parse an envelope strictly: at most 256 ASCII characters, five components, ``v1`` or ``v3``, a key id, a
    canonical decimal timestamp and a canonical 32-byte nonce and MAC. ``None`` when it is not valid."""
    if not isinstance(value, str) or not 1 <= len(value) <= 256 or any(ord(c) > 127 for c in value):
        return None
    parts = value.split(".")
    if len(parts) != 5:
        return None
    version, key_id, timestamp_text, nonce, mac_text = parts
    if version not in ("v1", "v3") or not _KEY_ID.fullmatch(key_id) or not _TIMESTAMP.fullmatch(timestamp_text):
        return None
    timestamp = int(timestamp_text)
    if timestamp > _MAXIMUM_TIMESTAMP:
        return None
    mac = _decode32(mac_text)
    if _decode32(nonce) is None or mac is None:
        return None
    return ForwardedIdentityEnvelope(version, key_id, timestamp_text, timestamp, nonce, mac)


def canonical_path(raw_target: str | None) -> str | None:
    """The path as signed: the escaped path before ``?``, with only the hex digits of percent escapes uppercased.

    It must start with ``/``, have valid escapes and hold no fragment, control or non-ASCII character. It is never
    decoded or normalized.
    """
    if not raw_target or raw_target[0] != "/" or any(c <= " " or c >= "\x7f" or c == "#" for c in raw_target):
        return None
    path = list(raw_target.split("?", 1)[0])
    index = 0
    while index < len(path):
        if path[index] == "%":
            if index + 2 >= len(path) or path[index + 1] not in _HEX or path[index + 2] not in _HEX:
                return None
            path[index + 1] = path[index + 1].upper()
            path[index + 2] = path[index + 2].upper()
            index += 2
        index += 1
    return "".join(path)


def _is_covered(name: str, tenant_header: str | None) -> bool:
    return (
        name.startswith(PRINCIPAL_HEADER)
        or name.startswith(ON_BEHALF_PREFIX)
        or name in COVERED_HEADERS
        or (bool(tenant_header) and name == tenant_header)
    )


def _is_credential(name: str) -> bool:
    return name == SIGNATURE_HEADER or name.startswith(PRINCIPAL_HEADER) or name.startswith(ON_BEHALF_PREFIX)


def _frame(value: str) -> str:
    return f"{len(value.encode('utf-8'))}:{value}\n"


@dataclass(frozen=True)
class CanonicalRequest:
    """The bytes an envelope signs, and the covered header values (lowercase names, outer whitespace stripped)."""

    data: bytes = field(repr=False)
    headers: dict[str, str]


def capture(raw_headers: Sequence[tuple[str, str]], tenant_header: str | None) -> dict[str, str] | None:
    """The single value of every header the verifier reads: the signature, the covered headers and the rehearsal
    headers, by lowercase name. ``None`` when one of them is sent more than once or the input is too large."""
    values: dict[str, list[str]] = {}
    for name, value in raw_headers:
        lower = name.lower()
        if lower == SIGNATURE_HEADER or _is_covered(lower, tenant_header) or lower in REHEARSAL_HEADERS:
            values.setdefault(lower, []).append(value)
            if len(values) > 68:
                return None
    captured: dict[str, str] = {}
    for name, sent in values.items():
        if len(name) > MAXIMUM_HEADER_LENGTH or len(sent) != 1 or len(sent[0]) > MAXIMUM_HEADER_LENGTH:
            return None
        captured[name] = sent[0]
    return captured


def canonicalize(
    method: str,
    raw_target: str | None,
    headers: dict[str, str],
    audience: str,
    envelope: ForwardedIdentityEnvelope,
    tenant_header: str | None = None,
) -> CanonicalRequest | None:
    """Build the canonical bytes of a request for an envelope from the captured headers.

    ``None`` when the request cannot be canonicalized: an invalid method or path, too many or too large covered
    headers, a value with a control or non-ASCII character, or a missing principal, principal id or principal name.
    """
    if not method or not _TOKEN.fullmatch(method) or any(c.islower() for c in method):
        return None
    path = canonical_path(raw_target)
    if path is None:
        return None
    names = sorted(
        name
        for name in headers
        if name != SIGNATURE_HEADER
        and (_is_covered(name, tenant_header) or (envelope.covers_rehearsal and name in REHEARSAL_HEADERS))
    )
    if len(names) > MAXIMUM_COVERED_HEADERS:
        return None
    text = [CANONICAL_PREFIX + envelope.version + "\n"]
    text.extend(
        _frame(value)
        for value in (
            audience,
            envelope.key_id,
            envelope.timestamp_text,
            envelope.nonce,
            method,
            path,
            str(len(names)),
        )
    )
    covered: dict[str, str] = {}
    length = sum(len(t) for t in text)
    for name in names:
        if not _TOKEN.fullmatch(name):
            return None
        value = headers[name].strip(" \t")
        if not _PRINTABLE.fullmatch(value):
            return None
        framed = _frame(name) + _frame(value)
        length += len(framed)
        if length > MAXIMUM_CANONICAL_LENGTH:
            return None
        text.append(framed)
        covered[name] = value
    if any(not covered.get(required) for required in (PRINCIPAL_HEADER, PRINCIPAL_ID_HEADER, PRINCIPAL_NAME_HEADER)):
        return None
    data = "".join(text).encode("utf-8")
    return None if len(data) > MAXIMUM_CANONICAL_LENGTH else CanonicalRequest(data, covered)


def decode_header_value(value: str) -> str | None:
    """Decode a forwarded header value that may use the RFC 8187 extended form, ``UTF-8''<percent-encoded>``.

    Returns the value itself when it is not in the extended form, and ``None`` when the extended form is invalid.
    """
    if value[:7].lower() != "utf-8''":
        return value
    encoded = value[7:]
    octets = bytearray()
    index = 0
    while index < len(encoded):
        character = encoded[index]
        if character == "%":
            escape = encoded[index + 1 : index + 3]
            if len(escape) != 2 or any(c not in _HEX for c in escape):
                return None
            octets.append(int(escape, 16))
            index += 3
            continue
        if ord(character) >= 0x80:
            return None
        octets.append(ord(character))
        index += 1
    try:
        return octets.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read_client_principal(encoded: str) -> dict[str, Any] | None:
    """Read the principal strictly: a non-blank ``userId``, a ``userDetails``, and ``userRoles`` and ``claims`` that are
    present and well formed. Property names are matched without regard to case and may not repeat."""
    try:
        text = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (binascii.Error, ValueError):
        return None

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key.lower() in result:
                raise ValueError("repeated property")
            result[key.lower()] = value
        return result

    try:
        parsed = json.loads(text, object_pairs_hook=unique)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    provider = parsed.get("identityprovider")
    user_id = parsed.get("userid")
    details = parsed.get("userdetails")
    roles = parsed.get("userroles")
    claims = parsed.get("claims")
    if (
        (provider is not None and not isinstance(provider, str))
        or not isinstance(user_id, str)
        or not user_id.strip()
        or not isinstance(details, str)
        or not isinstance(roles, list)
        or any(not isinstance(role, str) for role in roles)
        or not isinstance(claims, list)
    ):
        return None
    read_claims: list[dict[str, str]] = []
    for claim in claims:
        if not isinstance(claim, dict):
            return None
        claim_type, claim_value = claim.get("typ"), claim.get("val")
        if not isinstance(claim_type, str) or not claim_type or not isinstance(claim_value, str):
            return None
        read_claims.append({"typ": claim_type, "val": claim_value})
    return {
        "identityProvider": provider or "",
        "userId": user_id,
        "userDetails": details,
        "userRoles": list(roles),
        "claims": read_claims,
    }


_NAME_IDENTIFIER = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier"
_IDENTITY_PROVIDER = "urn:cratis:arc:identity:provider"


def _principal(client: dict[str, Any], subject: str) -> Any:
    """The principal of a verified forward. The subject and identity provider claims come from the forward itself,
    so a serialized claim cannot collide with what the ingress asserts."""
    claims = [
        c
        for c in client["claims"]
        if c["typ"] not in (_NAME_IDENTIFIER, "sub") and c["typ"].lower() != _IDENTITY_PROVIDER
    ]
    claims.append({"typ": "sub", "val": subject})
    if client["identityProvider"].strip():
        claims.append({"typ": _IDENTITY_PROVIDER, "val": client["identityProvider"]})
    return principal_from_client_principal({**client, "claims": claims}, user_id=subject, name=client["userDetails"])


class ForwardedIdentityReplayCache:
    """Remembers accepted nonces, per audience and key, until their envelope can no longer be fresh.

    Entries are never evicted while live: when ``capacity`` live entries are held, new envelopes are rejected.
    """

    def __init__(self, capacity: int = 100_000) -> None:
        self.capacity = capacity
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str, str], int] = {}

    def try_reserve(self, audience: str, key_id: str, nonce: str, expires_at: int, now: int) -> bool:
        """Reserve a nonce through ``expires_at`` (Unix seconds, inclusive); ``False`` when it was seen or the cache
        is full."""
        with self._lock:
            if len(self._entries) >= self.capacity or any(expiry < now for expiry in self._entries.values()):
                self._entries = {k: expiry for k, expiry in self._entries.items() if expiry >= now}
            key = (audience, key_id, nonce)
            if len(self._entries) >= self.capacity or key in self._entries:
                return False
            self._entries[key] = expires_at
            return True


SHARED_REPLAYS = ForwardedIdentityReplayCache()
"""The cache every verifier in the process shares by default."""


@dataclass(frozen=True)
class ForwardedRehearsalProof:
    """The rehearsal headers a verified ``v3`` proof covers for one request.

    A ``v3`` proof covers them whether or not they are present: an absent rehearsal is a proven production request. A
    ``v1`` proof proves nothing about a rehearsal.
    """

    rehearsal: str | None = None
    availability_overrides: str | None = None
    availability_override_permission: str | None = None


class SignedForwardedIdentityHandler:
    """The authentication handler that verifies the identity AuthProxy forwards and signs.

    Arc puts it first when ``ArcOptions.forwarded_identity`` is set, so a forwarded credential is authenticated by its
    signature or not at all.

    Args:
        options: The audience and keys.
        tenant_header: The tenant header the host resolves tenants from; covered like the identity headers.
        now: The current time in Unix seconds; the system clock by default.
        replays: Where accepted nonces are remembered; the cache the process shares by default.
        report: Receives a fixed reason code for every rejected credential; never a header value or a secret.
        on_behalf_of: How to verify on-behalf sessions; ``None`` rejects them.
        on_behalf_replays: Where accepted on-behalf assertions are remembered; the cache the process shares by default.
        client_certificate: Verify only requests whose immediate peer presents AuthProxy's client certificate, when
            required; any other request is anonymous to this handler.

    Raises:
        InvalidForwardedIdentityConfiguration: The options are not valid.
    """

    def __init__(
        self,
        options: ForwardedIdentityOptions,
        *,
        tenant_header: str | None = None,
        now: Callable[[], int] | None = None,
        replays: ForwardedIdentityReplayCache | None = None,
        report: Callable[[str], None] | None = None,
        on_behalf_of: OnBehalfOfOptions | None = None,
        on_behalf_replays: OnBehalfOfReplayCache | None = None,
        client_certificate: ForwardedIdentityClientCertificateOptions | None = None,
    ) -> None:
        self._configuration = _read_configuration(options)
        self._client_certificate = client_certificate
        self._on_behalf_of = on_behalf_of
        self._on_behalf_replays = on_behalf_replays
        self._tenant_header = tenant_header.strip().lower() if tenant_header and tenant_header.strip() else None
        self._now = now or (lambda: int(time.time()))
        self._replays = replays or SHARED_REPLAYS
        self._report = report

    def _reject(self, reason: str) -> AuthenticationResult:
        try:
            if self._report is not None:
                self._report(reason)
            else:
                logger.warning("A forwarded identity credential was rejected: %s", reason)
        except Exception:  # noqa: BLE001 - a failing reporter never changes the outcome
            pass
        return AuthenticationResult.failed(reason)

    async def authenticate(self, request: AuthenticationRequest) -> AuthenticationResult:
        if admit_request(request, self._client_certificate) not in (NOT_REQUIRED, AUTHENTICATED):
            return AuthenticationResult.anonymous()
        raw = list(request.raw_headers) if request.raw_headers else list(request.headers.items())
        if not any(_is_credential(name.lower()) for name, _ in raw):
            return AuthenticationResult.anonymous()
        configuration = self._configuration
        headers = capture(raw, self._tenant_header)
        envelope = parse_envelope(headers.get(SIGNATURE_HEADER)) if headers is not None else None
        raw_target = (
            request.raw_target if request.raw_target is not None else quote(request.path, safe="/%:@!$&'()*+,;=")
        )
        canonical = (
            canonicalize(request.method, raw_target, headers, configuration.audience, envelope, self._tenant_header)
            if headers is not None and envelope is not None
            else None
        )
        if envelope is None or canonical is None:
            return self._reject(INVALID_INPUT)
        now = self._now()
        key = configuration.keys.get(envelope.key_id)
        if envelope.timestamp < now - PAST_SECONDS or envelope.timestamp > now + FUTURE_SECONDS or key is None:
            return self._reject(REJECTED)
        if not hmac.compare_digest(hmac.new(key, canonical.data, hashlib.sha256).digest(), envelope.mac):
            return self._reject(REJECTED)
        client = _read_client_principal(canonical.headers[PRINCIPAL_HEADER])
        subject = decode_header_value(canonical.headers[PRINCIPAL_ID_HEADER])
        if client is None or subject is None or not subject.strip() or client["userId"] != subject:
            return self._reject(REJECTED)
        expires_at = envelope.timestamp + PAST_SECONDS
        if not self._replays.try_reserve(configuration.audience, envelope.key_id, envelope.nonce, expires_at, now):
            return self._reject(REJECTED)
        principal = _principal(client, subject)
        if any(name.startswith(ON_BEHALF_PREFIX) for name in canonical.headers):
            principal = self._on_behalf(request, canonical, raw_target, client, principal)
            if principal is None:
                return self._reject(INVALID_ACTOR)
        proof = None
        if envelope.covers_rehearsal:
            proof = ForwardedRehearsalProof(
                *(canonical.headers.get(name) or None for name in REHEARSAL_HEADERS)  # type: ignore[arg-type]
            )
        return AuthenticationResult("authenticated", principal, rehearsal_proof=proof)

    def _on_behalf(
        self,
        request: AuthenticationRequest,
        canonical: CanonicalRequest,
        raw_target: str,
        client: dict[str, Any],
        principal: Any,
    ) -> Any:
        """The principal with its verified actor, from the covered headers only; ``None`` when the forward does not
        verify. Only the two on-behalf headers of the contract may be present."""
        from .on_behalf import ACTOR_HEADER, ASSERTION_HEADER, OnBehalfOfForward, attach_actor

        headers = canonical.headers
        if any(n.startswith(ON_BEHALF_PREFIX) and n not in (ACTOR_HEADER, ASSERTION_HEADER) for n in headers):
            return None
        actor = headers.get(ACTOR_HEADER)
        strict = _read_client_principal(actor) if actor else None
        if strict is None:
            return None
        forward = OnBehalfOfForward(
            principal=headers[PRINCIPAL_HEADER],
            principal_id=headers[PRINCIPAL_ID_HEADER],
            actor=actor,
            assertion=headers.get(ASSERTION_HEADER),
            tenant=headers.get(self._tenant_header) if self._tenant_header else None,
            method=request.method,
            path=raw_target.split("?", 1)[0],
        )
        verified, _, _ = attach_actor(
            forward,
            principal,
            client["userId"],
            self._on_behalf_of,
            float(self._now()),
            replays=self._on_behalf_replays,
            strict_actor=strict,
        )
        return verified
