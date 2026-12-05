```python
from dataclasses import dataclass
from uuid import UUID

from cratis_arc import command
from cratis_chronicle import event_type
from pydantic import BaseModel, Field


@command
class ReserveBook(BaseModel):
    book_id: UUID = Field(json_schema_extra={"key": True})  # the event source id
    member: str

    def handle(self) -> "BookReserved":
        return BookReserved(self.member)


@event_type
@dataclass
class BookReserved:
    member: str
```
