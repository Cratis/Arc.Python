```python
from datetime import date
from uuid import UUID

from cratis_arc import command
from pydantic import BaseModel, Field

from library.lending import BookBorrowed


@command
class BorrowBook(BaseModel):
    book_id: UUID = Field(json_schema_extra={"key": True})  # the event source id
    member_email: str
    due_date: date

    def handle(self) -> BookBorrowed:
        return BookBorrowed(self.member_email, self.due_date)
```
