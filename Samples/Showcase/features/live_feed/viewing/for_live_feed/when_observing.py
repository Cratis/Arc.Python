# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Observing the live feed by author."""

from cratis_arc.testing import Scenario

from features.live_feed.posting.post_to_feed import PostToFeed
from features.live_feed.viewing.live_feed import LiveFeed


async def test_by_author_holds_only_that_authors_messages(scenario: Scenario) -> None:
    await scenario.execute(PostToFeed(author="ada", text="One"))
    await scenario.execute(PostToFeed(author="grace", text="Two"))

    result = await scenario.perform(LiveFeed.by_author, author="grace")

    assert [message.text for message in result.data] == ["Two"]
