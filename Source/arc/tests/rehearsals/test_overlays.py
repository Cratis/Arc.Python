# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import pytest
from cratis_arc import Arc, ArcOptions
from cratis_arc.rehearsals import (
    PRODUCTION_OVERLAY,
    ReadModelOverlay,
    ReadModelOverlayLayer,
    branch_suffix_for,
    current_read_model_overlay,
    enter_read_model_overlay,
)
from cratis_arc.rehearsals.overlays import EmptyReadModelOverlayLayer


def test_a_branch_suffix_is_what_chronicle_gives_the_branch() -> None:
    # The vectors of Arc on .NET's ReadModelOverlay specs.
    assert branch_suffix_for("a") == "zklycewkdo"
    assert branch_suffix_for("simulation-1") == "hrjj3msa7y"


def test_a_rehearsal_is_one_live_layer() -> None:
    overlay = ReadModelOverlay.for_rehearsal("Staging")
    assert overlay.suffixes == ("staging",)
    assert overlay.fork_point is None
    assert overlay.apply("accounts", 0) == "accounts~staging"
    assert overlay.layers[0].event_store_namespace("acme") == "acme~staging"
    assert overlay.layers[0].event_store_name("branch-tombstones") == "branch-tombstones"


def test_a_branch_of_production_sees_production_at_its_fork_point() -> None:
    overlay = ReadModelOverlay.for_branch("simulation-1", None, 42)
    assert overlay.suffixes == ("hrjj3msa7y",)
    assert overlay.fork_point == 42
    layer = overlay.layers[0]
    assert layer.event_store_namespace("Default") == "Default"
    assert layer.event_store_name("branch-tombstones") == "branch-tombstones~hrjj3msa7y"


def test_a_branch_of_a_rehearsal_sees_the_branch_then_the_rehearsal_live() -> None:
    overlay = ReadModelOverlay.for_branch("a", "Staging", 42)
    assert overlay.suffixes == ("staging~zklycewkdo", "staging")
    assert overlay.fork_point is None
    assert overlay.apply("accounts", 0) == "accounts~staging~zklycewkdo"
    assert overlay.layers[0].event_store_namespace("Default") == "Default~staging"
    assert overlay.layers[0].event_store_name("branch-tombstones") == "branch-tombstones~zklycewkdo"


def test_a_layer_names_a_rehearsal_or_a_branch() -> None:
    with pytest.raises(EmptyReadModelOverlayLayer):
        ReadModelOverlayLayer()
    assert ReadModelOverlayLayer("", "abc") == ReadModelOverlayLayer(None, "abc")


def test_reads_go_through_the_entered_overlay_then_the_rehearsal_then_production() -> None:
    arc = Arc("Overlays", packages=[], options=ArcOptions(environment="Development")).with_rehearsal("Staging")
    assert current_read_model_overlay(arc.context()) == PRODUCTION_OVERLAY
    in_staging = arc.context(rehearsal="Staging")
    assert current_read_model_overlay(in_staging) == ReadModelOverlay.for_rehearsal("Staging")
    branch = ReadModelOverlay.for_branch("a", "Staging")
    with enter_read_model_overlay(branch):
        assert current_read_model_overlay(in_staging) == branch
        assert current_read_model_overlay() == branch
    assert current_read_model_overlay(in_staging) == ReadModelOverlay.for_rehearsal("Staging")
    with arc.enter_rehearsal("Staging"):
        assert current_read_model_overlay() == ReadModelOverlay.for_rehearsal("Staging")
