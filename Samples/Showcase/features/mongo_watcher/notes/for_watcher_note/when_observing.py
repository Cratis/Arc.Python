# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observing the notes of a tenant."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cratis_arc.testing import Scenario
from cratis_arc_mongodb import MongoDB

from features.mongo_watcher.notes.watcher_note import WatcherNote

pytestmark = pytest.mark.mongodb


async def test_the_notes_are_in_the_order_they_were_written(mongodb: MongoDB, mongo_scenario: Scenario) -> None:
    now = datetime.now(UTC)
    notes = mongodb.collection(WatcherNote, tenant="acme")
    await notes.insert(WatcherNote(id=uuid4(), text="Second", created_at=now))
    await notes.insert(WatcherNote(id=uuid4(), text="First", created_at=now - timedelta(minutes=1)))

    result = await mongo_scenario.in_tenant("acme").perform(WatcherNote.observe_all)

    assert [note.text for note in result.data] == ["First", "Second"]
