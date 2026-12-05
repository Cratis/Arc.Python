```python
from cratis_arc import command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import Author, AuthorId, AuthorName


@command
class RegisterAuthor(BaseModel):
    id: AuthorId
    name: AuthorName

    async def handle(self, authors: Collection[Author]) -> None:
        await authors.insert(Author(id=self.id, name=self.name))
```
