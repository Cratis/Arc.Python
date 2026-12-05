```python
from dataclasses import dataclass
from uuid import UUID

from cratis_chronicle import ProjectionBuilder, event_type, projection
from pydantic import BaseModel

from library.catalog import BookReserved


@event_type
@dataclass
class BookAdded:
    title: str
    copies: int


class BookAvailability(BaseModel):
    id: UUID
    title: str
    available_copies: int


@projection(BookAvailability)
class BookAvailabilityProjection:
    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(BookAdded).set("available_copies", from_="copies")
        builder.from_(BookReserved).decrement("available_copies")
```
