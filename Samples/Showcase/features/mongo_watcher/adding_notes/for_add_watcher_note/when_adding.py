# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Adding watcher notes."""

import pytest
from cratis_arc.testing import Scenario

from features.mongo_watcher.adding_notes.add_watcher_note import AddWatcherNote
from features.mongo_watcher.notes.watcher_note import WatcherNote

pytestmark = pytest.mark.mongodb


async def test_the_note_is_stored(mongo_scenario: Scenario) -> None:
    await mongo_scenario.execute(AddWatcherNote(text="Remember the anvil"))

    result = await mongo_scenario.perform(WatcherNote.observe_all)

    assert [note.text for note in result.data] == ["Remember the anvil"]
