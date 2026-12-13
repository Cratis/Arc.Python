# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Admitting the immediate TLS peer that forwards identity, exactly as Arc on .NET does.

AuthProxy presents a client certificate on the TLS connection it opens to the application. With
``ArcOptions.forwarded_identity_client_certificate`` required, forwarded identity (unsigned headers, the signed ``v1``
and ``v3`` envelopes and on-behalf sessions) is read only from a connection whose client certificate chains to the
configured certificate authorities, is valid now, may be used for client authentication and names an allowed DNS
name. Signed forwarded identity ``v2`` always requires such a connection.

The certificate is the one the ASGI server reports through the ASGI TLS extension (``scope["extensions"]["tls"]``),
never a header: a certificate-forwarding header is not transport evidence.
"""

from __future__ import annotations

import datetime
import hashlib
import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

__all__ = [
    "AUTHENTICATED",
    "NOT_REQUIRED",
    "NO_CLIENT_CERTIFICATE",
    "NO_TRANSPORT_CERTIFICATE",
    "SHARED_HOP_LOGGING",
    "UNEXPECTED_IDENTITY",
    "UNTRUSTED_CERTIFICATE",
    "ForwardedIdentityClientCertificateOptions",
    "ForwardedIdentityClientCertificateTrust",
    "ForwardedIdentityHopLogging",
    "InvalidForwardedIdentityClientCertificate",
    "admit_hop",
    "admit_request",
    "carries_forwarded_identity",
    "client_certificate_chain_of",
    "validate_client_certificate_options",
]

logger = logging.getLogger("cratis_arc.authentication")

NOT_REQUIRED: Final = "not-required"
"""Client certificates are not required: the hop is not checked."""
AUTHENTICATED: Final = "authenticated"
"""The immediate peer presented a trusted client certificate with an allowed DNS name."""
NO_TRANSPORT_CERTIFICATE: Final = "no-transport-certificate"
"""The ASGI server reports no TLS connection details (no ASGI TLS extension)."""
NO_CLIENT_CERTIFICATE: Final = "no-client-certificate"
"""The connection is TLS, but the peer presented no client certificate."""
UNTRUSTED_CERTIFICATE: Final = "untrusted-certificate"
"""The certificate does not chain to the configured authorities, is not valid now or may not authenticate clients."""
UNEXPECTED_IDENTITY: Final = "unexpected-identity"
"""The certificate is trusted but names none of the allowed DNS names."""

MAXIMUM_BUNDLE_BYTES = 1024 * 1024
MINIMUM_RELOAD_INTERVAL = 5.0
_MAXIMUM_CACHED_CHAINS = 64


class InvalidForwardedIdentityClientCertificate(ValueError):
    """The client certificate admission options are not valid, or the trust bundle cannot be read."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"Forwarded identity client-certificate admission is not valid: {reason}")


@dataclass(frozen=True)
class ForwardedIdentityClientCertificateOptions:
    """Require AuthProxy's client certificate on every connection that forwards identity.

    Args:
        required: Read forwarded identity only from an admitted connection. Off by default for ``v1`` compatibility;
            signed forwarded identity ``v2`` refuses every request without an admitted connection either way.
        trusted_certificate_authorities_path: A PEM bundle of the certificate authorities that issue AuthProxy's client
            certificate, at most 1 MiB. It is reread after every ``reload_interval``.
        allowed_dns_names: The DNS names (subject alternative names) the client certificate may carry; exact, without
            wildcards. The common name is never used.
        reload_interval: Seconds between rereads of the bundle; at least 5.
    """

    required: bool = False
    trusted_certificate_authorities_path: str | None = None
    allowed_dns_names: Sequence[str] = ()
    reload_interval: float = 60.0


def _is_configured(options: ForwardedIdentityClientCertificateOptions) -> bool:
    names = list(options.allowed_dns_names or ())
    return (
        bool(options.trusted_certificate_authorities_path and options.trusted_certificate_authorities_path.strip())
        and options.reload_interval >= MINIMUM_RELOAD_INTERVAL
        and len(names) > 0
        and all(isinstance(n, str) and n.strip() and "*" not in n for n in names)
    )


def _cryptography() -> Any:
    try:
        from cryptography import x509
        from cryptography.x509 import verification
    except ImportError as error:  # pragma: no cover - the dev environment has it
        raise InvalidForwardedIdentityClientCertificate(
            "it needs the 'cryptography' package: install cratis-arc[forwarded-identity]"
        ) from error
    return x509, verification


def _normalize(name: str) -> str:
    return name.strip().rstrip(".").lower()


class ForwardedIdentityClientCertificateTrust:
    """The certificate authorities of one bundle path, reloaded on the first admission check after each interval.

    A missing, unreadable, empty, malformed or oversized replacement keeps the last good bundle and logs a warning
    with the path and the replacement's SHA-256, never its contents. Chain results are cached per certificate and
    bundle generation.
    """

    _stores: dict[str, ForwardedIdentityClientCertificateTrust] = {}
    _stores_lock = threading.Lock()

    def __init__(self, path: str, clock: Callable[[], float] | None = None) -> None:
        self.path = path
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._authorities: list[Any] = []
        self._hash: str | None = None
        self._generation = 0
        self._next_reload = 0.0
        self._chains: dict[tuple[str, int], tuple[bool, float]] = {}

    @classmethod
    def for_path(cls, path: str | None) -> ForwardedIdentityClientCertificateTrust:
        """The trust the process shares for a bundle path."""
        key = path or ""
        with cls._stores_lock:
            trust = cls._stores.get(key)
            if trust is None:
                trust = cls._stores[key] = cls(key)
            return trust

    @property
    def generation(self) -> int:
        """How many different valid bundles were loaded."""
        with self._lock:
            return self._generation

    def load(self, interval: float) -> bool:
        """Read the bundle now; whether any authority is loaded."""
        with self._lock:
            self._reload(interval)
            return len(self._authorities) > 0

    def admit(self, certificate: Any, options: ForwardedIdentityClientCertificateOptions) -> str:
        """Admit a client certificate (a ``cryptography`` certificate) against the options."""
        with self._lock:
            if not _is_configured(options):
                return UNTRUSTED_CERTIFICATE
            if self._clock() >= self._next_reload:
                self._reload(options.reload_interval)
            if not self._authorities or not self._builds_trusted_chain(certificate):
                return UNTRUSTED_CERTIFICATE
            allowed = {_normalize(n) for n in options.allowed_dns_names}
            return (
                AUTHENTICATED if any(_normalize(n) in allowed for n in _dns_names(certificate)) else UNEXPECTED_IDENTITY
            )

    def _reload(self, interval: float) -> None:
        self._next_reload = self._clock() + max(interval, MINIMUM_RELOAD_INTERVAL)
        digest: str | None = None
        try:
            x509, _ = _cryptography()
            with open(self.path, "rb") as bundle:
                data = bundle.read(MAXIMUM_BUNDLE_BYTES + 1)
            if len(data) > MAXIMUM_BUNDLE_BYTES:
                raise OSError("The forwarded identity CA bundle exceeds 1 MiB.")
            digest = hashlib.sha256(data).hexdigest().upper()
            if digest == self._hash:
                return
            authorities = x509.load_pem_x509_certificates(data)
            if not authorities or not all(_is_authority(c) for c in authorities):
                raise ValueError("The forwarded identity CA bundle contains no usable authorities.")
            self._authorities = list(authorities)
            self._hash = digest
            self._generation += 1
            self._chains.clear()
        except (OSError, ValueError, InvalidForwardedIdentityClientCertificate):
            logger.warning(
                "Forwarded identity trust bundle replacement unavailable at %s, SHA-256 %s; retaining last good bundle",
                self.path,
                digest or "unavailable",
            )

    def _builds_trusted_chain(self, certificate: Any) -> bool:
        _, verification = _cryptography()
        now = self._clock()
        moment = datetime.datetime.fromtimestamp(now, tz=datetime.UTC)
        if moment < certificate.not_valid_before_utc or moment > certificate.not_valid_after_utc:
            return False
        key = (_fingerprint(certificate), self._generation)
        cached = self._chains.get(key)
        if cached is not None and now < cached[1]:
            return cached[0]
        try:
            verifier = (
                verification.PolicyBuilder()
                .store(verification.Store(self._authorities))
                .time(moment)
                .build_client_verifier()
            )
            chain = verifier.verify(certificate, []).chain
            trusted = True
            expires = min(c.not_valid_after_utc.timestamp() for c in chain)
        except (verification.VerificationError, ValueError):
            trusted = False
            expires = now + 5
        if len(self._chains) >= _MAXIMUM_CACHED_CHAINS:
            self._chains.pop(next(iter(self._chains)))
        self._chains[key] = (trusted, expires)
        return trusted


def _is_authority(certificate: Any) -> bool:
    x509, _ = _cryptography()
    try:
        return bool(certificate.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
    except x509.ExtensionNotFound:
        return False


def _dns_names(certificate: Any) -> list[str]:
    x509, _ = _cryptography()
    try:
        names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return []
    return [str(n) for n in names.get_values_for_type(x509.DNSName)]


def _fingerprint(certificate: Any) -> str:
    from cryptography.hazmat.primitives import serialization

    return hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest().upper()


def validate_client_certificate_options(options: ForwardedIdentityClientCertificateOptions | None) -> None:
    """Refuse required admission that cannot work: no bundle path, no allowed DNS names, a wildcard name, a reload
    interval under 5 seconds, or a bundle that cannot be read. Nothing is checked when admission is not required.

    Raises:
        InvalidForwardedIdentityClientCertificate: The options cannot admit any connection.
    """
    if options is None or not options.required:
        return
    _cryptography()
    if not _is_configured(options):
        raise InvalidForwardedIdentityClientCertificate(
            "it requires a CA bundle, DNS SAN allowlist, and reload interval of at least 5 seconds"
        )
    if not ForwardedIdentityClientCertificateTrust.for_path(options.trusted_certificate_authorities_path).load(
        options.reload_interval
    ):
        raise InvalidForwardedIdentityClientCertificate("the trust bundle is unavailable or invalid")


def client_certificate_chain_of(scope: Any) -> tuple[str, ...] | None:
    """The client certificate chain (PEM, the client's first) the ASGI server reports through the ASGI TLS extension.

    ``None`` when the server reports no TLS details; empty when the peer presented no certificate.
    """
    extensions = scope.get("extensions") if hasattr(scope, "get") else None
    tls = extensions.get("tls") if isinstance(extensions, dict) else None
    if not isinstance(tls, dict):
        return None
    chain = tls.get("client_cert_chain") or ()
    return tuple(c.decode("ascii") if isinstance(c, bytes) else str(c) for c in chain)


def _certificate(pem: str) -> Any:
    x509, _ = _cryptography()
    try:
        return x509.load_pem_x509_certificate(pem.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None


def admit_hop(
    chain: Sequence[str] | None, options: ForwardedIdentityClientCertificateOptions | None
) -> tuple[str, Any]:
    """Admit the immediate peer of a request: the admission and the client certificate it presented, if any."""
    if options is None or not options.required:
        return NOT_REQUIRED, None
    if chain is None:
        return NO_TRANSPORT_CERTIFICATE, None
    if not chain:
        return NO_CLIENT_CERTIFICATE, None
    certificate = _certificate(chain[0])
    if certificate is None:
        return UNTRUSTED_CERTIFICATE, None
    trust = ForwardedIdentityClientCertificateTrust.for_path(options.trusted_certificate_authorities_path)
    return trust.admit(certificate, options), certificate


class ForwardedIdentityHopLogging:
    """Warns about refused hops at most once per reason per minute, with the certificate's SHA-256 fingerprint and
    subject and how many warnings were suppressed; never a header value or the certificate itself."""

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._warnings: dict[str, tuple[float, int]] = {}

    def report(self, reason: str, certificate: Any = None) -> None:
        with self._lock:
            now = self._clock()
            previous = self._warnings.get(reason)
            if previous is not None and now - previous[0] < 60:
                self._warnings[reason] = (previous[0], previous[1] + 1)
                return
            fingerprint = _fingerprint(certificate) if certificate is not None else "none"
            subject = certificate.subject.rfc4514_string() if certificate is not None else "none"
            logger.warning(
                "Forwarded identity refused: %s; certificate %s (%s); suppressed %d",
                reason,
                fingerprint,
                subject,
                previous[1] if previous is not None else 0,
            )
            self._warnings[reason] = (now, 0)


SHARED_HOP_LOGGING = ForwardedIdentityHopLogging()
"""The warning limiter the process shares by default."""

_IDENTITY_PREFIXES = ("x-ms-client-principal", "x-cratis-on-behalf", "x-cratis-forwarded-identity-signature")


def carries_forwarded_identity(names: Sequence[str]) -> bool:
    """Whether a request carries forwarded identity: a client principal, on-behalf or signature header."""
    return any(name.lower().startswith(_IDENTITY_PREFIXES) for name in names)


def admit_request(
    request: Any,
    options: ForwardedIdentityClientCertificateOptions | None,
    logging_: ForwardedIdentityHopLogging | None = None,
) -> str:
    """Admit the immediate peer of an :class:`~cratis_arc.authentication.AuthenticationRequest`.

    A refused hop of a request that carries forwarded identity is reported (rate limited).
    """
    admission, certificate = admit_hop(getattr(request, "client_certificate_chain", None), options)
    if admission not in (NOT_REQUIRED, AUTHENTICATED):
        names = [name for name, _ in request.raw_headers] if request.raw_headers else list(request.headers)
        if carries_forwarded_identity(names):
            (logging_ or SHARED_HOP_LOGGING).report(admission, certificate)
    return admission
