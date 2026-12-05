```python
from __future__ import annotations

from cratis_arc import Observable, command, query, read_model
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import AuthorId, AuthorName


@command
class RegisterAuthor(BaseModel):
    id: AuthorId
    name: AuthorName

    async def handle(self, authors: Collection[Author]) -> None:
        await authors.insert(Author(id=self.id, name=self.name))


@read_model
class Author(BaseModel):
    id: AuthorId
    name: AuthorName

    @query
    async def all_authors(authors: Collection[Author]) -> Observable[list[Author]]:
        return await authors.observe()
```
