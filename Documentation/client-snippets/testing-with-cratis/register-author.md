```python
# library/authoring.py
from dataclasses import dataclass
from uuid import UUID

from cratis_arc import command
from cratis_chronicle import event_type
from pydantic import BaseModel, Field


@command
class RegisterAuthor(BaseModel):
    author_id: UUID = Field(json_schema_extra={"key": True})  # the event source id
    name: str

    def handle(self) -> "AuthorRegistered":
        return AuthorRegistered(self.name)


@event_type
@dataclass
class AuthorRegistered:
    name: str
```
