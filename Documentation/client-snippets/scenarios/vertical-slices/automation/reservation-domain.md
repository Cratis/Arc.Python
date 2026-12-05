```python
# library/reservations/__init__.py
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from cratis_arc import concept
from cratis_chronicle import event_type

from library.members import MemberId


# A concept used as a command's `id` or key is the event source id.
@concept
@dataclass(frozen=True)
class ReservationId:
    value: UUID

    @staticmethod
    def new() -> ReservationId:
        return ReservationId(uuid4())


@concept
@dataclass(frozen=True)
class ISBN:
    value: str


@event_type
@dataclass
class BookReserved:
    """Records a book held for a member until the collection deadline."""

    isbn: ISBN
    member_id: MemberId
    expires_at: datetime


@event_type
@dataclass
class ReservationCancelled:
    """Records that a reservation was canceled without collection."""

    isbn: ISBN
    member_id: MemberId


@event_type
@dataclass
class BookBorrowedFromReservation:
    """Records that the member collected the reserved book."""

    isbn: ISBN
    member_id: MemberId
```
