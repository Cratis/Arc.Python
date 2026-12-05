# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Viewing the live feed: all messages, or those of one author, pushed as they are posted."""

from __future__ import annotations

from datetime import datetime

from cratis_arc import Observable, query, read_model
from pydantic import BaseModel

from ..live_feed_store import LiveFeedStore


@read_model
class LiveFeed(BaseModel):
    """A message in the live feed."""

    author: str
    text: str
    posted_at: datetime

    @query
    def all(feed: LiveFeedStore) -> Observable[list[LiveFeed]]:
        """Every message, pushed again each time one is posted."""
        return feed.messages

    @query
    def by_author(author: str, feed: LiveFeedStore) -> Observable[list[LiveFeed]]:
        """The messages of one author, pushed again each time any message is posted."""
        return feed.by_author(author)
