# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import json
from pathlib import Path

import pytest
from cratis_arc.availability import ManifestError, decode
from cratis_arc.availability.manifest import decide

VECTORS = Path(__file__).parent / "specification" / "vectors"


def _cases() -> list[tuple[str, dict, dict]]:
    files = sorted(VECTORS.glob("*.json"))
    assert files, "no vector files found"
    cases = []
    for file in files:
        document = json.loads(file.read_text(encoding="utf-8"))
        assert document["format"] == "cratis-availability-vectors" and document["version"] == 1
        for case in document["cases"]:
            cases.append((f"{document['name']}: {case['name']}", document["manifest"], case))
    assert cases, "no case runs"
    return cases


@pytest.mark.parametrize(("name", "manifest", "case"), _cases(), ids=lambda v: v if isinstance(v, str) else "")
async def test_vector(name: str, manifest: dict, case: dict) -> None:
    context = dict(case.get("context") or {})
    if "arguments" in case:
        context["arguments"] = case["arguments"]
    decision = await decide(decode(manifest), case["part"], context)
    expect = case["expect"]
    assert decision["available"] is expect["available"], name
    if not expect["available"]:
        assert decision["reason"] == expect["reason"], name


def test_decode_rejects_other_documents() -> None:
    with pytest.raises(ManifestError):
        decode('{"format": "cratis-availability-manifest", "version": 2}')
    with pytest.raises(ManifestError):
        decode("not json")
