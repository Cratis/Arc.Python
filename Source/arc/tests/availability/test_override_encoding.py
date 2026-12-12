# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import pytest
from cratis_arc.availability import (
    AvailabilityOverrides,
    OverrideDecodeError,
    OverrideDecodeFailure,
    OverrideManifest,
    decode_overrides,
    encode_overrides,
)
from cratis_arc.rehearsals import OverridePermission

# The published vector of the shared contract (Cratis/Architecture#71).
MANIFEST = OverrideManifest.of(["Preview", "Plus"], ["Fleet/Billing", "Fleet"])
VECTOR = "v1.69cd5d8b63aa83f5.gQ"


def test_the_entries_are_audiences_then_paths_each_sorted_ordinal() -> None:
    assert MANIFEST.entries == ("audience:Plus", "audience:Preview", "part:Fleet", "part:Fleet/Billing")


def test_the_manifest_version_is_the_published_one() -> None:
    assert MANIFEST.version == "69cd5d8b63aa83f5"


def test_ordinal_order_is_by_code_unit_not_by_culture() -> None:
    manifest = OverrideManifest.of(["b", "B", "a", "Ab"], [])
    assert manifest.entries == ("audience:Ab", "audience:B", "audience:a", "audience:b")


def test_encoding_the_published_vector() -> None:
    assert encode_overrides(MANIFEST, {"audience:Plus": "on", "part:Fleet/Billing": "off"}) == VECTOR


def test_decoding_the_published_vector() -> None:
    assert decode_overrides(VECTOR, MANIFEST) == AvailabilityOverrides(
        enabled_audiences=("Plus",), disabled_paths=("Fleet/Billing",)
    )


def test_trailing_zero_bytes_are_left_out_and_nothing_is_empty() -> None:
    manifest = OverrideManifest.of([f"A{i}" for i in range(9)], [])
    assert encode_overrides(manifest, {"audience:A0": "off"}) == f"v1.{manifest.version}.Ag"
    assert encode_overrides(manifest, {}) == f"v1.{manifest.version}."
    assert decode_overrides(f"v1.{manifest.version}.", manifest).is_empty
    assert decode_overrides(f"v1.{manifest.version}.AgAA", manifest).disabled_audiences == ("A0",)


@pytest.mark.parametrize(
    ("text", "failure"),
    [
        ("v2.69cd5d8b63aa83f5.gQ", OverrideDecodeFailure.UNSUPPORTED_ENCODING),
        ("v1.0123456789abcdef.gQ", OverrideDecodeFailure.MANIFEST_VERSION_MISMATCH),
        ("v1.69CD5D8B63AA83F5.gQ", OverrideDecodeFailure.MALFORMED),
        ("v1.69cd5d8b63aa83f5", OverrideDecodeFailure.MALFORMED),
        ("v1.69cd5d8b63aa83f5.gQ.x", OverrideDecodeFailure.MALFORMED),
        ("v1.69cd5d8b63aa83f5.gQ==", OverrideDecodeFailure.MALFORMED),
        ("v1.69cd5d8b63aa83f5.g+", OverrideDecodeFailure.MALFORMED),
        ("v1.69cd5d8b63aa83f5.gR", OverrideDecodeFailure.MALFORMED),
        ("v1.69cd5d8b63aa83f5.gQA", OverrideDecodeFailure.MALFORMED),
        ("v1.69cd5d8b63aa83f5.Aw", OverrideDecodeFailure.UNASSIGNED_SWITCH_VALUE),
        ("v1.69cd5d8b63aa83f5." + "A" * 16400, OverrideDecodeFailure.MALFORMED),
    ],
)
def test_what_cannot_be_decoded(text: str, failure: OverrideDecodeFailure) -> None:
    with pytest.raises(OverrideDecodeError) as raised:
        decode_overrides(text, MANIFEST)
    assert raised.value.failure is failure


def test_bits_beyond_the_entries_are_malformed() -> None:
    manifest = OverrideManifest.of(["A", "B"], [])
    with pytest.raises(OverrideDecodeError):
        decode_overrides(f"v1.{manifest.version}.EA", manifest)


def test_the_permission_limits_what_applies() -> None:
    overrides = decode_overrides(VECTOR, MANIFEST)
    assert overrides.permitted_by(OverridePermission.WIDEN) == overrides
    assert overrides.permitted_by(OverridePermission.NARROW) == AvailabilityOverrides(disabled_paths=("Fleet/Billing",))
    assert overrides.permitted_by(OverridePermission.NONE).is_empty
