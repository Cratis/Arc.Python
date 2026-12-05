```python
from dataclasses import dataclass
from uuid import UUID

from cratis_arc import ValidationResult, command, concept, validator
from cratis_chronicle import ProjectionBuilder, event_type, projection
from pydantic import BaseModel


# A concept field named `id` (or a key) is the event source id.
@concept
@dataclass(frozen=True)
class Isbn:
    value: str


@concept
@dataclass(frozen=True)
class MemberId:
    value: UUID


@event_type
@dataclass
class CopyAdded:
    pass


@event_type
@dataclass
class BookBorrowed:
    member: MemberId


@event_type
@dataclass
class BookReturned:
    member: MemberId


class BookStock(BaseModel):
    id: Isbn
    available: int = 0


@projection(BookStock)
class BookStockProjection:
    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(CopyAdded).increment("available")
        builder.from_(BookBorrowed).decrement("available")
        builder.from_(BookReturned).increment("available")


# Arc for Python has no read protection yet: the validator reads the stock, but a competing borrow
# appended between that read and this append is not detected.
@command(event_source_id="isbn")
class BorrowBook(BaseModel):
    isbn: Isbn
    member: MemberId

    def handle(self) -> BookBorrowed:
        return BookBorrowed(self.member)


@validator(BorrowBook)
def copies_are_available(command: BorrowBook, stock: BookStock | None) -> ValidationResult | None:
    if stock is None or stock.available <= 0:
        return ValidationResult.error("No copies of this book are available.", ["isbn"])
    return None
```
