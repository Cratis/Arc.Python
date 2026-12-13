# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Admitting the forwarding hop by its client certificate, as Arc on .NET does."""

import datetime
import logging
from pathlib import Path
from typing import Any

import pytest
from cratis_arc import Arc, ArcOptions
from cratis_arc.authentication import AuthenticationRequest, ForwardedIdentityHandler
from cratis_arc.forwarded_identity import SignedForwardedIdentityHandler
from cratis_arc.forwarded_identity_hop import (
    AUTHENTICATED,
    NO_CLIENT_CERTIFICATE,
    NO_TRANSPORT_CERTIFICATE,
    NOT_REQUIRED,
    UNEXPECTED_IDENTITY,
    UNTRUSTED_CERTIFICATE,
    ForwardedIdentityClientCertificateOptions,
    ForwardedIdentityClientCertificateTrust,
    ForwardedIdentityHopLogging,
    InvalidForwardedIdentityClientCertificate,
    admit_hop,
    client_certificate_chain_of,
    validate_client_certificate_options,
)
from cryptography.x509.oid import ExtendedKeyUsageOID

from .certificates import NOW, Authority, bundle
from .test_forwarded_identity import OPTIONS, envelope, identity, request


def required(path: Path, *names: str, interval: float = 60.0) -> ForwardedIdentityClientCertificateOptions:
    return ForwardedIdentityClientCertificateOptions(
        required=True,
        trusted_certificate_authorities_path=str(path),
        allowed_dns_names=names or ("proxy.test",),
        reload_interval=interval,
    )


@pytest.fixture
def authority() -> Authority:
    return Authority()


@pytest.fixture
def trusted(tmp_path: Path, authority: Authority) -> ForwardedIdentityClientCertificateOptions:
    path = tmp_path / "authproxy-client-ca.pem"
    path.write_text(bundle(authority))
    return required(path)


def test_without_required_admission_the_hop_is_not_checked() -> None:
    assert admit_hop(None, None) == (NOT_REQUIRED, None)
    assert admit_hop(None, ForwardedIdentityClientCertificateOptions())[0] == NOT_REQUIRED


def test_the_exact_admitted_peer_is_authenticated(
    authority: Authority, trusted: ForwardedIdentityClientCertificateOptions
) -> None:
    assert admit_hop([authority.leaf()], trusted)[0] == AUTHENTICATED
    assert admit_hop([authority.leaf(["PROXY.Test"])], trusted)[0] == AUTHENTICATED


def test_no_tls_details_or_no_certificate_is_not_admitted(trusted: ForwardedIdentityClientCertificateOptions) -> None:
    assert admit_hop(None, trusted)[0] == NO_TRANSPORT_CERTIFICATE
    assert admit_hop([], trusted)[0] == NO_CLIENT_CERTIFICATE
    assert admit_hop(["not a certificate"], trusted)[0] == UNTRUSTED_CERTIFICATE


@pytest.mark.parametrize(
    "make, admission",
    [
        (lambda a, other: other.leaf(), UNTRUSTED_CERTIFICATE),
        (
            lambda a, other: a.leaf(
                not_before=NOW - datetime.timedelta(days=20), not_after=NOW - datetime.timedelta(days=1)
            ),
            UNTRUSTED_CERTIFICATE,
        ),
        (lambda a, other: a.leaf(not_before=NOW + datetime.timedelta(days=1)), UNTRUSTED_CERTIFICATE),
        (lambda a, other: a.leaf(usages=(ExtendedKeyUsageOID.SERVER_AUTH,)), UNTRUSTED_CERTIFICATE),
        (lambda a, other: a.leaf(["other.test"]), UNEXPECTED_IDENTITY),
        (lambda a, other: a.leaf(["*.test"]), UNEXPECTED_IDENTITY),
        (lambda a, other: a.leaf(None, common_name="proxy.test"), UNTRUSTED_CERTIFICATE),
    ],
    ids=["wrong-ca", "expired", "not-yet-valid", "wrong-eku", "wrong-san", "wildcard", "cn-only"],
)
def test_every_negative_control_is_refused(
    authority: Authority, trusted: ForwardedIdentityClientCertificateOptions, make: Any, admission: str
) -> None:
    assert admit_hop([make(authority, Authority("Other CA"))], trusted)[0] == admission


def test_both_authorities_are_trusted_while_they_rotate(tmp_path: Path, authority: Authority) -> None:
    successor = Authority("Successor CA")
    path = tmp_path / "rotation.pem"
    path.write_text(bundle(authority, successor))
    options = required(path)
    assert admit_hop([authority.leaf()], options)[0] == AUTHENTICATED
    assert admit_hop([successor.leaf()], options)[0] == AUTHENTICATED


def test_the_bundle_reloads_and_keeps_the_last_good_one(
    tmp_path: Path, authority: Authority, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "reloading.pem"
    path.write_text(bundle(authority))
    clock = {"now": NOW.timestamp()}
    trust = ForwardedIdentityClientCertificateTrust(str(path), clock=lambda: clock["now"])
    assert trust.load(5) and trust.generation == 1
    assert trust.load(5) and trust.generation == 1  # unchanged content
    successor = Authority("Successor CA")
    path.write_text(bundle(successor))
    assert trust.load(5) and trust.generation == 2
    with caplog.at_level(logging.WARNING, logger="cratis_arc.authentication"):
        path.write_text("-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----\n")
        assert trust.load(5) and trust.generation == 2
        path.write_bytes(b"#" * (1024 * 1024 + 1))
        assert trust.load(5) and trust.generation == 2
        path.write_text(authority.leaf())  # a client certificate is not an authority
        assert trust.load(5) and trust.generation == 2
        path.unlink()
        assert trust.load(5) and trust.generation == 2
    warnings = [r for r in caplog.records if "retaining last good bundle" in r.getMessage()]
    assert len(warnings) == 4
    assert all("BEGIN" not in r.getMessage() for r in warnings)
    options = required(path, interval=5)
    assert trust.admit(_certificate(successor.leaf()), options) == AUTHENTICATED
    assert trust.admit(_certificate(authority.leaf()), options) == UNTRUSTED_CERTIFICATE


def test_an_oversized_initial_bundle_loads_nothing(tmp_path: Path) -> None:
    path = tmp_path / "oversized.pem"
    path.write_bytes(b"#" * (1024 * 1024 + 1))
    assert not ForwardedIdentityClientCertificateTrust(str(path)).load(5)


def _certificate(pem: str) -> Any:
    from cryptography import x509

    return x509.load_pem_x509_certificate(pem.encode())


@pytest.mark.parametrize(
    "change",
    [
        {"trusted_certificate_authorities_path": None},
        {"trusted_certificate_authorities_path": " "},
        {"allowed_dns_names": ()},
        {"allowed_dns_names": ("*.test",)},
        {"allowed_dns_names": ("",)},
        {"reload_interval": 4.9},
        {"trusted_certificate_authorities_path": "/nonexistent/authproxy-client-ca.pem"},
    ],
)
def test_every_invalid_required_configuration_is_refused(
    trusted: ForwardedIdentityClientCertificateOptions, change: dict[str, Any]
) -> None:
    import dataclasses

    with pytest.raises(InvalidForwardedIdentityClientCertificate):
        validate_client_certificate_options(dataclasses.replace(trusted, **change))


def test_an_application_with_invalid_required_admission_does_not_build() -> None:
    options = ForwardedIdentityClientCertificateOptions(required=True)
    with pytest.raises(InvalidForwardedIdentityClientCertificate):
        Arc("Hop", packages=[], options=ArcOptions(forwarded_identity_client_certificate=options)).build()


def test_admission_not_required_is_not_validated() -> None:
    validate_client_certificate_options(ForwardedIdentityClientCertificateOptions())


def test_an_application_with_required_admission_warns_that_the_server_must_request_certificates(
    trusted: ForwardedIdentityClientCertificateOptions, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="cratis_arc"):
        Arc("Hop", packages=[], options=ArcOptions(forwarded_identity_client_certificate=trusted)).build()
    assert any("ASGI TLS extension" in r.getMessage() for r in caplog.records)


def test_the_chain_comes_from_the_asgi_tls_extension_only() -> None:
    assert client_certificate_chain_of({"type": "http"}) is None
    assert client_certificate_chain_of({"extensions": {"tls": {"client_cert_chain": []}}}) == ()
    assert client_certificate_chain_of({"extensions": {"tls": {"client_cert_chain": ["a", "b"]}}}) == ("a", "b")
    assert client_certificate_chain_of({"extensions": {"tls": None}}) is None


def test_hop_warnings_are_limited_to_one_per_reason_per_minute(
    authority: Authority, caplog: pytest.LogCaptureFixture
) -> None:
    clock = {"now": 0.0}
    limiter = ForwardedIdentityHopLogging(clock=lambda: clock["now"])
    certificate = _certificate(authority.leaf())
    with caplog.at_level(logging.WARNING, logger="cratis_arc.authentication"):
        limiter.report(UNEXPECTED_IDENTITY, certificate)
        limiter.report(UNEXPECTED_IDENTITY, certificate)
        limiter.report(NO_CLIENT_CERTIFICATE)
        clock["now"] = 60.0
        limiter.report(UNEXPECTED_IDENTITY, certificate)
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 3
    assert "CN=proxy.test" in messages[0] and "suppressed 0" in messages[0]
    assert "(none)" in messages[1]
    assert "suppressed 1" in messages[2]


# -- the hop gates v1, v3, unsigned and on-behalf forwarding --------------------------------------------------------


def with_chain(sent: AuthenticationRequest, chain: Any) -> AuthenticationRequest:
    import dataclasses

    return dataclasses.replace(sent, client_certificate_chain=chain)


async def test_a_v1_envelope_is_verified_only_from_an_admitted_hop(
    authority: Authority, trusted: ForwardedIdentityClientCertificateOptions
) -> None:
    from cratis_arc.forwarded_identity import ForwardedIdentityReplayCache

    def handler() -> SignedForwardedIdentityHandler:
        return SignedForwardedIdentityHandler(
            OPTIONS,
            now=lambda: 1_700_000_000,
            replays=ForwardedIdentityReplayCache(),
            client_certificate=trusted,
        )

    sent = request(identity(), signature=envelope())
    assert (await handler().authenticate(sent)).outcome == "anonymous"
    assert (await handler().authenticate(with_chain(sent, []))).outcome == "anonymous"
    assert (await handler().authenticate(with_chain(sent, [Authority().leaf()]))).outcome == "anonymous"
    assert (await handler().authenticate(with_chain(sent, [authority.leaf()]))).outcome == "authenticated"


async def test_unsigned_and_on_behalf_headers_are_read_only_from_an_admitted_hop(
    authority: Authority, trusted: ForwardedIdentityClientCertificateOptions
) -> None:
    handler = ForwardedIdentityHandler(client_certificate=trusted)
    sent = request(identity(), signature=None)
    assert (await handler.authenticate(sent)).outcome == "anonymous"
    assert (await handler.authenticate(with_chain(sent, [authority.leaf()]))).principal.id == "u"
    on_behalf = request(identity(**{"x-cratis-on-behalf-actor": "e30="}), signature=None)
    # Not admitted: anonymous, not even a rejected forward.
    assert (await handler.authenticate(on_behalf)).outcome == "anonymous"
    assert (await handler.authenticate(with_chain(on_behalf, [authority.leaf()]))).outcome == "failed"
