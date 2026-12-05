```python
# library/reservations/expiry_management.py
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from cratis_arc import Arc, Result, ValidationResult, command
from cratis_arc_mongodb import MongoDB
from cratis_chronicle import ProjectionBuilder, event_type, projection, reactor
from pydantic import BaseModel, Field

from library.members import MemberId
from library.reservations import (
    ISBN,
    BookBorrowedFromReservation,
    BookReserved,
    ReservationCancelled,
    ReservationId,
)

# ─── Read Model ───────────────────────────────────────────────────────────────


class ReservationDueForExpiry(BaseModel):
    id: ReservationId
    expires_at: datetime


@projection(ReservationDueForExpiry)
class ReservationDueForExpiryProjection:
    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(BookReserved)
        builder.removed_with(BookBorrowedFromReservation)
        builder.removed_with(ReservationCancelled)
        builder.removed_with(ReservationExpired)


class PendingReservation(BaseModel):
    id: ReservationId
    isbn: ISBN
    member_id: MemberId
    expires_at: datetime


# Passive: not kept in a store; built from the events when a command reads it.
@projection(PendingReservation, active=False)
class PendingReservationProjection:
    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(BookReserved)
        builder.removed_with(BookBorrowedFromReservation)
        builder.removed_with(ReservationCancelled)
        builder.removed_with(ReservationExpired)


# ─── Event ────────────────────────────────────────────────────────────────────


@event_type
@dataclass
class ReservationExpired:
    """Records the expiry of a reservation that was not collected in time."""

    isbn: ISBN
    member_id: MemberId


@event_type
@dataclass
class DailyTick:
    """Records the scheduler's daily opportunity to check overdue reservations."""

    occurred_at: datetime


# ─── Command ──────────────────────────────────────────────────────────────────


@command
class CancelExpiredReservation(BaseModel):
    reservation_id: ReservationId = Field(json_schema_extra={"key": True})

    def provide(self) -> datetime:
        return datetime.now(UTC)

    def handle(
        self, reservation: PendingReservation | None, now: datetime
    ) -> Result[ReservationExpired, ValidationResult]:
        if reservation is None:
            return Result.failure(
                ValidationResult.error("There is no pending reservation to expire", ["reservation_id"])
            )

        if reservation.expires_at > now:
            return Result.failure(ValidationResult.error("The reservation has not expired yet", ["reservation_id"]))

        return Result.success(ReservationExpired(reservation.isbn, reservation.member_id))


# ─── Reactor ──────────────────────────────────────────────────────────────────


# Register it so its dependencies are injected: arc.services.add_singleton(ReservationExpiryReactor)
# Not replayable: replaying the event log must not expire reservations again.
@reactor(replayable=False)
class ReservationExpiryReactor:
    def __init__(self, arc: Arc, mongodb: MongoDB) -> None:
        self.arc = arc
        self.reservations = mongodb.collection(ReservationDueForExpiry)

    async def daily_tick(self, event: DailyTick) -> None:
        expired = await self.reservations.find({"expires_at": {"$lte": event.occurred_at}})

        for reservation in expired:
            result = await self.arc.execute(CancelExpiredReservation(reservation_id=reservation.id))
            # A rejected command means the reservation was already handled or is no longer due.
            if not result.is_authorized or result.has_exceptions:
                raise ReservationExpiryFailed(reservation.id)


class ReservationExpiryFailed(Exception):
    def __init__(self, reservation_id: ReservationId) -> None:
        super().__init__(f"Could not expire reservation '{reservation_id}'.")
```
