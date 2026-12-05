```python
from uuid import UUID

from cratis_arc import command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.cqrs import Author


@command
class RegisterAuthor(BaseModel):
    id: UUID
    name: str

    async def handle(self, authors: Collection[Author]) -> None:
        await authors.insert(Author(id=self.id, name=self.name))
```
