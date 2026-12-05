# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""A query that says nothing about who may perform it: the namespace rule in main.py decides."""

from __future__ import annotations

from datetime import UTC, datetime

from cratis_arc import query, read_model
from pydantic import BaseModel


@read_model
class CrossCuttingAuthorizationStatus(BaseModel):
    """A status message and when it was produced."""

    message: str
    checked_at: datetime

    @query
    def secured() -> CrossCuttingAuthorizationStatus:
        """The current secured status."""
        return CrossCuttingAuthorizationStatus(
            message="Query authorized and executed through a cross-cutting rule.", checked_at=datetime.now(UTC)
        )
