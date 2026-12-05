# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Posting to the live feed: a validated command whose effect subscribers see at once."""

from __future__ import annotations

from datetime import UTC, datetime

from cratis_arc import command
from pydantic import BaseModel, Field

from ..live_feed_store import LiveFeedStore
from ..viewing.live_feed import LiveFeed


class LiveFeedMessage(BaseModel):
    """The message a poster gets back."""

    author: str
    text: str
    posted_at: datetime


@command
class PostToFeed(BaseModel):
    """Post a message to the live feed."""

    author: str = Field(min_length=1, max_length=50)
    text: str = Field(min_length=1, max_length=280)

    def handle(self, feed: LiveFeedStore) -> LiveFeedMessage:
        posted_at = datetime.now(UTC)
        feed.post(LiveFeed(author=self.author, text=self.text, posted_at=posted_at))
        return LiveFeedMessage(author=self.author, text=self.text, posted_at=posted_at)
