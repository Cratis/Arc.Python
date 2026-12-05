```python
from dataclasses import dataclass

from cratis_arc import command
from cratis_chronicle import event_type
from pydantic import BaseModel

from library.authors.author_id import AuthorId


@command
class RegisterAuthor(BaseModel):
    id: AuthorId
    name: str

    def handle(self) -> "AuthorRegistered":
        return AuthorRegistered(self.name)


@event_type
@dataclass
class AuthorRegistered:
    name: str
```
