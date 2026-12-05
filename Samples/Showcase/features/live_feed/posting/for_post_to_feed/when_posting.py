# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Posting to the live feed."""

from cratis_arc.testing import Scenario

from features.live_feed.posting.post_to_feed import PostToFeed
from features.live_feed.viewing.live_feed import LiveFeed


async def test_the_message_is_returned_and_reaches_the_feed(scenario: Scenario) -> None:
    result = await scenario.execute(PostToFeed(author="ada", text="Hello"))

    assert result.is_success
    assert result.response.text == "Hello"
    feed = await scenario.perform(LiveFeed.all)
    assert [(message.author, message.text) for message in feed.data][-1] == ("ada", "Hello")


async def test_a_message_without_text_is_rejected(scenario: Scenario) -> None:
    result = await scenario.execute(PostToFeed.model_construct(author="ada", text=""))

    assert not result.is_valid
