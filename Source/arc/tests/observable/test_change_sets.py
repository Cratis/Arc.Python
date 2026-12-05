# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from __future__ import annotations

from typing import Any

import pytest
from cratis_arc.change_sets import ChangeSetShaper, TransferMode, compute_change_set, reproduces_order


def wire(items: Any, success: bool = True) -> dict[str, Any]:
    return {"isSuccess": success, "data": items, "paging": {}}


@pytest.mark.parametrize(
    ("raw", "mode"),
    [
        ("full", TransferMode.FULL),
        ("FULL", TransferMode.FULL),
        ("Delta", TransferMode.DELTA),
        ("bogus", TransferMode.DEFAULT),
        (None, TransferMode.DEFAULT),
        (3, TransferMode.DEFAULT),
    ],
)
def test_transfer_mode_is_case_insensitive_and_unknown_is_no_preference(raw: Any, mode: TransferMode) -> None:
    assert TransferMode.parse(raw) is mode


def test_change_set_reports_added_replaced_and_removed_by_identity() -> None:
    previous = [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}, {"id": 3, "v": "c"}]
    current = [{"id": 1, "v": "a"}, {"id": 2, "v": "B"}, {"id": 4, "v": "d"}]
    change_set = compute_change_set(previous, current, "id")
    assert change_set.to_wire() == {
        "added": [{"id": 4, "v": "d"}],
        "replaced": [{"id": 2, "v": "B"}],
        "removed": [{"id": 3, "v": "c"}],
    }


def test_first_change_set_reports_everything_added() -> None:
    assert compute_change_set(None, [{"id": 1}], "id").added == [{"id": 1}]


def test_order_is_reproduced_only_when_appending_added_items_matches() -> None:
    previous = [{"id": 1}, {"id": 2}]
    appended = [{"id": 1}, {"id": 2}, {"id": 3}]
    inserted = [{"id": 3}, {"id": 1}, {"id": 2}]
    assert reproduces_order(compute_change_set(previous, appended, "id"), previous, appended, "id")
    assert not reproduces_order(compute_change_set(previous, inserted, "id"), previous, inserted, "id")


def test_delta_sends_first_snapshot_then_only_change_sets() -> None:
    shaper = ChangeSetShaper(TransferMode.DELTA, ordered=False)
    first = shaper.shape(wire([{"id": 1}]))
    assert first["data"] == [{"id": 1}] and "changeSet" not in first
    second = shaper.shape(wire([{"id": 1}, {"id": 2}]))
    assert "data" not in second
    assert second["changeSet"] == {"added": [{"id": 2}], "replaced": [], "removed": []}


def test_delta_on_an_ordered_query_sends_the_snapshot_when_the_order_changes() -> None:
    shaper = ChangeSetShaper(TransferMode.DELTA, ordered=True)
    shaper.shape(wire([{"id": 2}]))
    appended = shaper.shape(wire([{"id": 2}, {"id": 3}]))
    assert "changeSet" in appended and "data" not in appended
    inserted = shaper.shape(wire([{"id": 1}, {"id": 2}, {"id": 3}]))
    assert inserted["data"] == [{"id": 1}, {"id": 2}, {"id": 3}] and "changeSet" not in inserted


def test_full_mode_never_sends_a_change_set() -> None:
    shaper = ChangeSetShaper(TransferMode.FULL, ordered=False)
    shaper.shape(wire([{"id": 1}]))
    assert "changeSet" not in shaper.shape(wire([{"id": 2}]))


def test_no_preference_sends_snapshot_and_change_set_every_time() -> None:
    shaper = ChangeSetShaper(TransferMode.DEFAULT, ordered=False)
    first = shaper.shape(wire([{"id": 1}]))
    assert first["data"] == [{"id": 1}] and first["changeSet"]["added"] == [{"id": 1}]
    second = shaper.shape(wire([{"id": 1}]))
    assert second["data"] == [{"id": 1}] and second["changeSet"] == {"added": [], "replaced": [], "removed": []}


def test_items_without_identity_are_always_sent_as_snapshots() -> None:
    shaper = ChangeSetShaper(TransferMode.DELTA, ordered=False)
    shaper.shape(wire([{"name": "a"}]))
    second = shaper.shape(wire([{"name": "a"}, {"name": "b"}]))
    assert second["data"] == [{"name": "a"}, {"name": "b"}] and "changeSet" not in second


def test_identity_key_is_configurable_and_matched_in_camel_case() -> None:
    shaper = ChangeSetShaper(TransferMode.DELTA, ordered=False, identity_key="book_isbn")
    shaper.shape(wire([{"bookIsbn": "x", "title": "A"}]))
    second = shaper.shape(wire([{"bookIsbn": "x", "title": "B"}]))
    assert second["changeSet"]["replaced"] == [{"bookIsbn": "x", "title": "B"}]


def test_identity_key_matches_case_insensitively() -> None:
    shaper = ChangeSetShaper(TransferMode.DELTA, ordered=False)
    shaper.shape(wire([{"ID": 1}]))
    assert shaper.shape(wire([]))["changeSet"]["removed"] == [{"ID": 1}]


def test_failures_and_non_list_data_pass_through() -> None:
    shaper = ChangeSetShaper(TransferMode.DELTA, ordered=False)
    failed = wire([{"id": 1}], success=False)
    assert shaper.shape(failed) is failed
    single = wire({"id": 1})
    assert shaper.shape(single) is single
