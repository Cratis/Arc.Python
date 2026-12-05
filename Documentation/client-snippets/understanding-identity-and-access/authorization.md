```python
from __future__ import annotations

from enum import StrEnum

from cratis_arc import Observable, command, query, read_model
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import AuthorId, AuthorName


class LibraryRole(StrEnum):  # the application's role names, in one place
    LIBRARIAN = "Librarian"


@command(roles=[LibraryRole.LIBRARIAN])  # only a Librarian may register an author
class RegisterAuthor(BaseModel):
    id: AuthorId
    name: AuthorName

    async def handle(self, authors: Collection[Author]) -> None:
        await authors.insert(Author(id=self.id, name=self.name))


@read_model
class Author(BaseModel):
    id: AuthorId
    name: AuthorName

    @query(allow_anonymous=True)  # the public catalog is open to everyone
    async def all_authors(c: Collection[Author]) -> Observable[list[Author]]:
        return await c.observe()
```
