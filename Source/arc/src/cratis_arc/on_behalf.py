# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Acting on behalf of a user: verifying the sessions Cratis AuthProxy forwards for a support person or an agent.

AuthProxy forwards an on-behalf session with the represented user's ``x-ms-client-principal`` headers plus two of
its own: ``x-cratis-on-behalf-actor``, the actor's client principal, and ``x-cratis-on-behalf-assertion``, an RS256
compact JSON Web Signature binding the two. Arc verifies the assertion exactly as Arc on .NET does
(``OnBehalfOfAssertionVerifier`` and ``OnBehalfOfForwardBinding``): signature, issuer, audience, lifetime, purpose,
service, the hashes of both principals, tenant, method, target and replay. The represented user stays the principal
and is authorized; the actor becomes :attr:`~cratis_arc.Principal.actor`, whose roles never authorize anything.

On-behalf forwarding is off until :class:`OnBehalfOfOptions` are given (``ArcOptions.on_behalf_of``). Until then, and
whenever a check fails, a request carrying either header fails authentication: it never continues as the
represented user alone.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import math
import re
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .context import Principal

__all__ = [
    "ACTOR_HEADER",
    "ASSERTION_HEADER",
    "FORWARD_PURPOSE",
    "MAXIMUM_LIFETIME_SECONDS",
    "MINIMUM_KEY_SIZE",
    "OnBehalfOfAssertion",
    "OnBehalfOfFailures",
    "OnBehalfOfForward",
    "OnBehalfOfOptions",
    "OnBehalfOfReplayCache",
    "OnBehalfOfSigningKey",
    "OnBehalfOfSigningKeys",
    "RsaPublicKey",
    "attach_actor",
    "check_binding",
    "is_on_behalf_forward",
    "normalize_path",
    "read_public_key",
    "sha256_of",
    "verify_assertion",
    "verify_rs256",
]

logger = logging.getLogger("cratis_arc.on_behalf")

ACTOR_HEADER = "x-cratis-on-behalf-actor"
"""The actor's client principal: standard, padded base64 of its UTF-8 JSON."""
ASSERTION_HEADER = "x-cratis-on-behalf-assertion"
"""The RS256 compact JWS binding the represented user and the actor."""
FORWARD_PURPOSE = "on-behalf-forward"
MAXIMUM_LIFETIME_SECONDS = 5 * 60
MINIMUM_KEY_SIZE = 2048


class OnBehalfOfFailures:
    """Why an on-behalf forward was rejected; the same texts as Arc on .NET."""

    NOT_ENABLED = "Not authenticated - on-behalf forwarding is not enabled on this host"
    MISCONFIGURED = "Not authenticated - on-behalf forwarding is misconfigured"
    MISSING_REPRESENTED_USER = "Not authenticated - on-behalf forward does not identify the represented user"
    REPEATED_HEADER = "Not authenticated - an on-behalf header was repeated"
    MISSING_ACTOR = "Not authenticated - on-behalf forward has an empty actor"
    INVALID_ACTOR = "Not authenticated - invalid representation of the on-behalf actor"
    ACTOR_IS_REPRESENTED_USER = "Not authenticated - an identity cannot act on behalf of itself"
    MISSING_ASSERTION = "Not authenticated - on-behalf forward carries no assertion"
    MALFORMED_ASSERTION = "Not authenticated - the on-behalf assertion is malformed"
    UNSUPPORTED_ALGORITHM = "Not authenticated - the on-behalf assertion is not signed with RS256"
    UNKNOWN_SIGNING_KEY = "Not authenticated - the on-behalf assertion is signed with an unknown key"
    INVALID_SIGNATURE = "Not authenticated - the on-behalf assertion signature is invalid"
    INVALID_ISSUER = "Not authenticated - the on-behalf assertion has the wrong issuer"
    INVALID_AUDIENCE = "Not authenticated - the on-behalf assertion has the wrong audience"
    MISSING_LIFETIME = "Not authenticated - the on-behalf assertion has no nbf or exp"
    NOT_YET_VALID = "Not authenticated - the on-behalf assertion is not yet valid"
    EXPIRED = "Not authenticated - the on-behalf assertion has expired"
    LIFETIME_TOO_LONG = "Not authenticated - the on-behalf assertion lives longer than five minutes"
    SERVICE_MISMATCH = "Not authenticated - the on-behalf assertion is for another service"
    WRONG_PURPOSE = "Not authenticated - the on-behalf assertion is not for a forwarded request"
    MISSING_TOKEN_ID = "Not authenticated - the on-behalf assertion has no jti"
    PRINCIPAL_MISMATCH = "Not authenticated - the on-behalf assertion does not match the represented user's headers"
    ACTOR_MISMATCH = "Not authenticated - the on-behalf assertion does not match the actor header"
    TENANT_MISMATCH = "Not authenticated - the on-behalf assertion is for another tenant"
    METHOD_MISMATCH = "Not authenticated - the on-behalf assertion is for another HTTP method"
    TARGET_MISMATCH = "Not authenticated - the on-behalf assertion is for another target"
    REPLAYED = "Not authenticated - the on-behalf assertion has already been used"


# -- configuration ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class OnBehalfOfSigningKey:
    """One of AuthProxy's signing keys: its key identifier and its RSA public key in PEM form."""

    key_id: str
    public_key_pem: str


@dataclass(frozen=True)
class OnBehalfOfOptions:
    """Verifying the on-behalf sessions AuthProxy forwards.

    Args:
        issuer: AuthProxy's ``OnBehalf:Attestation:Issuer``.
        audience: AuthProxy's ``OnBehalf:Attestation:Audience``.
        signing_keys: AuthProxy's public keys, RSA of at least 2048 bits in PEM form. Never a private key.
        service: The name of this application in AuthProxy's ``Services``; empty turns the service check off.
        clock_skew: Seconds of clock difference allowed on ``nbf`` and ``exp``.
        enabled: Turn verification on; off, every on-behalf forward fails authentication.
    """

    issuer: str = ""
    audience: str = ""
    signing_keys: Sequence[OnBehalfOfSigningKey] = field(default_factory=tuple)
    service: str = ""
    clock_skew: float = 30.0
    enabled: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "signing_keys", tuple(self.signing_keys))


@dataclass(frozen=True)
class RsaPublicKey:
    """An RSA public key: its modulus and public exponent."""

    modulus: int
    exponent: int

    @property
    def size(self) -> int:
        """The key size in bits."""
        return self.modulus.bit_length()


def _der(data: bytes, offset: int, expected: int) -> tuple[bytes, int]:
    """The value of the DER element of tag ``expected`` at ``offset``, and the offset after it."""
    if offset + 2 > len(data) or data[offset] != expected:
        raise ValueError("unexpected DER")
    length = data[offset + 1]
    offset += 2
    if length & 0x80:
        count = length & 0x7F
        if count == 0 or count > 4 or offset + count > len(data):
            raise ValueError("unexpected DER length")
        length = int.from_bytes(data[offset : offset + count], "big")
        offset += count
    if offset + length > len(data):
        raise ValueError("truncated DER")
    return data[offset : offset + length], offset + length


_RSA_ENCRYPTION = bytes.fromhex("2a864886f70d010101")
_PEM = re.compile(r"-----BEGIN (RSA PUBLIC KEY|PUBLIC KEY)-----(.*?)-----END \1-----", re.DOTALL)


def _rsa_public_key(der: bytes) -> RsaPublicKey:
    sequence, end = _der(der, 0, 0x30)
    if end != len(der):
        raise ValueError("trailing DER")
    modulus, offset = _der(sequence, 0, 0x02)
    exponent, offset = _der(sequence, offset, 0x02)
    if offset != len(sequence):
        raise ValueError("trailing DER")
    return RsaPublicKey(int.from_bytes(modulus, "big"), int.from_bytes(exponent, "big"))


def read_public_key(pem: str) -> RsaPublicKey | None:
    """The RSA public key of a PEM ``PUBLIC KEY`` (SubjectPublicKeyInfo) or ``RSA PUBLIC KEY`` (PKCS#1), or ``None``
    when it holds neither."""
    found = _PEM.search(pem)
    if found is None:
        return None
    try:
        der = base64.b64decode("".join(found.group(2).split()), validate=True)
        if found.group(1) == "RSA PUBLIC KEY":
            key = _rsa_public_key(der)
        else:
            info, end = _der(der, 0, 0x30)
            if end != len(der):
                return None
            algorithm, offset = _der(info, 0, 0x30)
            identifier, _ = _der(algorithm, 0, 0x06)
            if identifier != _RSA_ENCRYPTION:
                return None
            bits, offset = _der(info, offset, 0x03)
            if offset != len(info) or not bits or bits[0] != 0:
                return None
            key = _rsa_public_key(bits[1:])
    except (ValueError, binascii.Error):
        return None
    if key.modulus <= 0 or key.exponent < 3 or key.exponent % 2 == 0:
        return None
    return key


class OnBehalfOfSigningKeys:
    """The signing keys of :class:`OnBehalfOfOptions`, read once, or the problem that makes them unusable."""

    def __init__(self, keys: Mapping[str, RsaPublicKey], problem: str | None) -> None:
        self._keys = dict(keys)
        self.problem = problem

    def get(self, key_id: str) -> RsaPublicKey | None:
        return self._keys.get(key_id)

    @staticmethod
    def of(options: OnBehalfOfOptions) -> OnBehalfOfSigningKeys:
        """The keys of ``options``; read once per distinct options."""
        return _read_keys(options)


@lru_cache(maxsize=32)
def _read_keys(options: OnBehalfOfOptions) -> OnBehalfOfSigningKeys:
    if not options.issuer.strip() or not options.audience.strip():
        return OnBehalfOfSigningKeys({}, "an issuer and an audience are required")
    if not options.signing_keys:
        return OnBehalfOfSigningKeys({}, "at least one signing key is required")
    keys: dict[str, RsaPublicKey] = {}
    for configured in options.signing_keys:
        problem = None
        if configured is None or not configured.key_id.strip():
            problem = "every signing key needs a key identifier"
        elif not configured.public_key_pem.strip():
            problem = f"the signing key '{configured.key_id}' has no public key"
        elif "private key" in configured.public_key_pem.lower():
            problem = f"the signing key '{configured.key_id}' is a private key - configure the public key only"
        else:
            key = read_public_key(configured.public_key_pem)
            if key is None:
                problem = f"the signing key '{configured.key_id}' is not an RSA public key in PEM form"
            elif key.size < MINIMUM_KEY_SIZE:
                problem = f"the signing key '{configured.key_id}' is shorter than {MINIMUM_KEY_SIZE} bits"
            elif configured.key_id in keys:
                problem = f"the key identifier '{configured.key_id}' is configured more than once"
            else:
                keys[configured.key_id] = key
        if problem is not None:
            return OnBehalfOfSigningKeys({}, problem)
    return OnBehalfOfSigningKeys(keys, None)


# -- the assertion ----------------------------------------------------------------------------------------------------

_BASE64URL = re.compile(r"^[A-Za-z0-9_-]+$")
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _decode_base64url(value: str) -> bytes | None:
    if not value or len(value) % 4 == 1 or _BASE64URL.match(value) is None:
        return None
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        return None


def sha256_of(header_value: str) -> str:
    """The unpadded base64url SHA-256 of a header value, as ``principal_hash`` and ``actor_hash`` carry it."""
    digest = hashlib.sha256(header_value.encode("ascii", "replace")).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def verify_rs256(key: RsaPublicKey, data: bytes, signature: bytes) -> bool:
    """Whether ``signature`` is the RSASSA-PKCS1-v1_5 SHA-256 signature of ``data`` with ``key``.

    The whole encoded message is rebuilt and compared, so nothing about its padding is parsed.
    """
    length = (key.modulus.bit_length() + 7) // 8
    if len(signature) != length:
        return False
    value = int.from_bytes(signature, "big")
    if value >= key.modulus:
        return False
    encoded = pow(value, key.exponent, key.modulus).to_bytes(length, "big")
    digest_info = _SHA256_DIGEST_INFO + hashlib.sha256(data).digest()
    padding = length - len(digest_info) - 3
    if padding < 8:
        return False
    expected = b"\x00\x01" + b"\xff" * padding + b"\x00" + digest_info
    return hmac.compare_digest(encoded, expected)


@dataclass(frozen=True)
class OnBehalfOfAssertion:
    """What a verified assertion binds."""

    subject: str
    actor_subject: str
    tenant: str | None
    principal_hash: str
    actor_hash: str
    method: str | None
    target: str | None
    token_id: str
    expires: float


def _string(element: Mapping[str, Any], name: str) -> str | None:
    value = element.get(name)
    return value if isinstance(value, str) else None


def _time(element: Mapping[str, Any], name: str) -> float | None:
    value = element.get(name)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value) or value < 0 or value > 253_402_300_799:
        return None
    return float(math.floor(value))


def _has_audience(payload: Mapping[str, Any], audience: str) -> bool:
    value = payload.get("aud")
    if isinstance(value, str):
        return value == audience
    if isinstance(value, list):
        return any(isinstance(entry, str) and entry == audience for entry in value)
    return False


def verify_assertion(
    token: str, keys: OnBehalfOfSigningKeys, options: OnBehalfOfOptions, now: float
) -> tuple[str | None, OnBehalfOfAssertion | None]:
    """Verify the signature and the claims of an assertion. Returns the failure, or the assertion."""
    parts = token.split(".")
    decoded = [_decode_base64url(part) for part in parts] if len(parts) == 3 else []
    if len(decoded) != 3 or any(part is None for part in decoded):
        return OnBehalfOfFailures.MALFORMED_ASSERTION, None
    try:
        header = json.loads(decoded[0])  # type: ignore[arg-type]
        payload = json.loads(decoded[1])  # type: ignore[arg-type]
    except (ValueError, UnicodeDecodeError):
        return OnBehalfOfFailures.MALFORMED_ASSERTION, None
    if not isinstance(header, dict) or not isinstance(payload, dict):
        return OnBehalfOfFailures.MALFORMED_ASSERTION, None

    if "crit" in header:
        return OnBehalfOfFailures.MALFORMED_ASSERTION, None
    if _string(header, "alg") != "RS256":
        return OnBehalfOfFailures.UNSUPPORTED_ALGORITHM, None
    key_id = _string(header, "kid")
    key = keys.get(key_id) if key_id else None
    if key is None:
        return OnBehalfOfFailures.UNKNOWN_SIGNING_KEY, None
    if not verify_rs256(key, f"{parts[0]}.{parts[1]}".encode("ascii"), decoded[2]):  # type: ignore[arg-type]
        return OnBehalfOfFailures.INVALID_SIGNATURE, None

    if _string(payload, "iss") != options.issuer:
        return OnBehalfOfFailures.INVALID_ISSUER, None
    if not _has_audience(payload, options.audience):
        return OnBehalfOfFailures.INVALID_AUDIENCE, None
    not_before, expires = _time(payload, "nbf"), _time(payload, "exp")
    if not_before is None or expires is None:
        return OnBehalfOfFailures.MISSING_LIFETIME, None
    issued_at = _time(payload, "iat")
    start = min(issued_at if issued_at is not None else not_before, not_before)
    if expires - start > MAXIMUM_LIFETIME_SECONDS:
        return OnBehalfOfFailures.LIFETIME_TOO_LONG, None
    if now + options.clock_skew < not_before:
        return OnBehalfOfFailures.NOT_YET_VALID, None
    if now - options.clock_skew >= expires:
        return OnBehalfOfFailures.EXPIRED, None
    if _string(payload, "purpose") != FORWARD_PURPOSE:
        return OnBehalfOfFailures.WRONG_PURPOSE, None
    if options.service and _string(payload, "svc") != options.service:
        return OnBehalfOfFailures.SERVICE_MISMATCH, None
    token_id = _string(payload, "jti")
    if not token_id:
        return OnBehalfOfFailures.MISSING_TOKEN_ID, None
    subject, principal_hash = _string(payload, "sub"), _string(payload, "principal_hash")
    if not subject or not principal_hash:
        return OnBehalfOfFailures.PRINCIPAL_MISMATCH, None
    act = payload.get("act")
    actor_subject = _string(act, "sub") if isinstance(act, dict) else None
    actor_hash = _string(payload, "actor_hash")
    if not actor_subject or not actor_hash:
        return OnBehalfOfFailures.ACTOR_MISMATCH, None
    return None, OnBehalfOfAssertion(
        subject,
        actor_subject,
        _string(payload, "tenant"),
        principal_hash,
        actor_hash,
        _string(payload, "htm"),
        _string(payload, "htu"),
        token_id,
        expires,
    )


# -- the binding to the request ---------------------------------------------------------------------------------------


def normalize_path(path: str) -> str | None:
    """A request path compared after percent-decoding, except that ``%2F`` stays encoded so ``/a%2Fb`` and ``/a/b``
    remain different; ``None`` when it is not valid UTF-8 once decoded."""
    octets = bytearray()
    index = 0
    while index < len(path):
        character = path[index]
        hexadecimal = path[index + 1 : index + 3]
        if character == "%" and len(hexadecimal) == 2 and all(c in "0123456789abcdefABCDEF" for c in hexadecimal):
            octet = int(hexadecimal, 16)
            octets.extend(b"%2F" if octet == 0x2F else bytes([octet]))
            index += 3
        else:
            octets.extend(character.encode("utf-8", "surrogatepass"))
            index += 1
    try:
        return octets.decode("utf-8")
    except UnicodeDecodeError:
        return None


@dataclass(frozen=True)
class OnBehalfOfForward:
    """The parts of a request an assertion is bound to: the represented user's principal and principal-id headers,
    the actor and assertion headers, the tenant header, the method and the path the application received."""

    principal: str
    principal_id: str
    actor: str | None
    assertion: str | None
    tenant: str | None
    method: str
    path: str


def _hash_matches(expected: str, header_value: str) -> bool:
    return hmac.compare_digest(expected.encode("utf-8"), sha256_of(header_value).encode("ascii"))


def check_binding(assertion: OnBehalfOfAssertion, forward: OnBehalfOfForward, represented_user_id: str) -> str | None:
    """Whether ``assertion`` binds this forward: the represented user, the actor, the tenant, method and target."""
    from .forwarded_identity import decode_header_value

    if (
        not _hash_matches(assertion.principal_hash, forward.principal)
        or assertion.subject != represented_user_id
        or decode_header_value(forward.principal_id) != represented_user_id
    ):
        return OnBehalfOfFailures.PRINCIPAL_MISMATCH
    if not _hash_matches(assertion.actor_hash, forward.actor or ""):
        return OnBehalfOfFailures.ACTOR_MISMATCH
    if forward.tenant and assertion.tenant != forward.tenant:
        return OnBehalfOfFailures.TENANT_MISMATCH
    if assertion.method is not None and assertion.method != forward.method:
        return OnBehalfOfFailures.METHOD_MISMATCH
    if assertion.target is not None:
        signed = normalize_path(assertion.target) if assertion.target.startswith("/") else None
        received = normalize_path(forward.path)
        if signed is None or received is None or signed != received:
            return OnBehalfOfFailures.TARGET_MISMATCH
    return None


class OnBehalfOfReplayCache:
    """Remembers accepted ``jti`` values until their assertion can no longer be valid, in this process."""

    _PURGE_EVERY = 1024

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[str, float] = {}
        self._recorded = 0

    def try_record(self, token_id: str, keep_until: float, now: float) -> bool:
        """Record ``token_id`` through ``keep_until``; ``False`` when it was seen and is still kept."""
        with self._lock:
            self._recorded += 1
            if self._recorded % self._PURGE_EVERY == 0:
                self._seen = {k: until for k, until in self._seen.items() if until > now}
            until = self._seen.get(token_id)
            if until is not None and until > now:
                return False
            self._seen[token_id] = keep_until
            return True


SHARED_REPLAYS = OnBehalfOfReplayCache()
"""The cache every verifier in the process shares by default."""


def is_on_behalf_forward(names: Sequence[str] | Mapping[str, Any]) -> bool:
    """Whether a request carries either on-behalf header (names in lowercase)."""
    return any(name in (ACTOR_HEADER, ASSERTION_HEADER) for name in names)


_REJECTED = {"count": 0}
_REJECTED_LOCK = threading.Lock()


def _report(failure: str) -> None:
    """The first rejected forward in a process is a warning; later ones are debug, so forged headers cannot flood the
    logs."""
    with _REJECTED_LOCK:
        _REJECTED["count"] += 1
        first = _REJECTED["count"] == 1
    logger.log(logging.WARNING if first else logging.DEBUG, "An on-behalf forward was rejected: %s", failure)


def _read_actor(encoded: str) -> dict[str, Any] | None:
    """The actor's client principal, read like any client principal: names matched without regard to case, a
    ``userId`` required."""
    try:
        parsed = json.loads(base64.b64decode(encoded, validate=True).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    lowered = {str(k).lower(): v for k, v in parsed.items()}
    user_id = lowered.get("userid")
    details = lowered.get("userdetails")
    provider = lowered.get("identityprovider")
    roles = lowered.get("userroles")
    claims = lowered.get("claims")
    if not isinstance(user_id, str) or not user_id.strip():
        return None
    return {
        "identityProvider": provider if isinstance(provider, str) else "",
        "userId": user_id,
        "userDetails": details if isinstance(details, str) else "",
        "userRoles": [r for r in roles if isinstance(r, str)] if isinstance(roles, list) else [],
        "claims": [
            {"typ": c["typ"], "val": c["val"]}
            for c in (claims if isinstance(claims, list) else [])
            if isinstance(c, dict) and isinstance(c.get("typ"), str) and c["typ"] and isinstance(c.get("val"), str)
        ],
    }


def attach_actor(
    forward: OnBehalfOfForward,
    represented: Principal,
    represented_user_id: str,
    options: OnBehalfOfOptions | None,
    now: float,
    *,
    replays: OnBehalfOfReplayCache | None = None,
    strict_actor: dict[str, Any] | None = None,
) -> tuple[Principal | None, str | None, float]:
    """Verify an on-behalf forward for the represented user ``represented``, whose client principal has the
    ``userId`` ``represented_user_id``, and give the principal with its actor.

    Returns ``(principal, None, valid_until)`` when the forward is verified, otherwise ``(None, failure, 0)``; the
    failure is logged. ``strict_actor`` is the actor's client principal when the caller already read it strictly.
    """
    failure, principal, valid_until = _attach(
        forward, represented, represented_user_id, options, now, replays, strict_actor
    )
    if failure is not None:
        _report(failure)
    return principal, failure, valid_until


def _attach(
    forward: OnBehalfOfForward,
    represented: Principal,
    represented_user_id: str,
    options: OnBehalfOfOptions | None,
    now: float,
    replays: OnBehalfOfReplayCache | None,
    strict_actor: dict[str, Any] | None,
) -> tuple[str | None, Principal | None, float]:
    from .forwarded_identity import _principal

    if options is None or not options.enabled:
        return OnBehalfOfFailures.NOT_ENABLED, None, 0
    if not represented_user_id.strip() or not forward.principal or not forward.principal_id:
        return OnBehalfOfFailures.MISSING_REPRESENTED_USER, None, 0
    if "," in (forward.actor or "") or "," in (forward.assertion or ""):
        return OnBehalfOfFailures.REPEATED_HEADER, None, 0
    if not (forward.actor or "").strip():
        return OnBehalfOfFailures.MISSING_ACTOR, None, 0
    if not (forward.assertion or "").strip():
        return OnBehalfOfFailures.MISSING_ASSERTION, None, 0
    keys = OnBehalfOfSigningKeys.of(options)
    if keys.problem is not None:
        return f"{OnBehalfOfFailures.MISCONFIGURED}: {keys.problem}", None, 0
    failure, assertion = verify_assertion(forward.assertion or "", keys, options, now)
    if failure is None and assertion is not None:
        failure = check_binding(assertion, forward, represented_user_id)
    if failure is not None or assertion is None:
        return failure, None, 0
    actor = strict_actor if strict_actor is not None else _read_actor(forward.actor or "")
    if actor is None or not str(actor.get("userId", "")).strip():
        return OnBehalfOfFailures.INVALID_ACTOR, None, 0
    if actor["userId"] != assertion.actor_subject:
        return OnBehalfOfFailures.ACTOR_MISMATCH, None, 0
    if actor["userId"] == represented_user_id:
        return OnBehalfOfFailures.ACTOR_IS_REPRESENTED_USER, None, 0
    keep_until = assertion.expires + options.clock_skew
    if not (replays or SHARED_REPLAYS).try_record(assertion.token_id, keep_until, now):
        return OnBehalfOfFailures.REPLAYED, None, 0
    return None, replace(represented, actor=_principal(actor, actor["userId"])), keep_until
