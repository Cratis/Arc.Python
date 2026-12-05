# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The identity of an author."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class AuthorId:
    """Identifies an author, and is the event source id of the author's events."""

    value: UUID

    @staticmethod
    def new() -> AuthorId:
        """A new, unique author identity."""
        return AuthorId(uuid4())
