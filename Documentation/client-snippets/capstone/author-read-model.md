```python
from __future__ import annotations

from cratis_arc import Observable, query, read_model
from cratis_arc_mongodb import Collection
from cratis_chronicle import ProjectionBuilder, projection
from pydantic import BaseModel

from library.authors.author_id import AuthorId
from library.authors.register_author import AuthorRegistered


@read_model
class Author(BaseModel):
    id: AuthorId
    name: str

    @query
    async def all_authors(collection: Collection[Author]) -> Observable[list[Author]]:
        return await collection.observe()


@projection(Author)
class AuthorProjection:
    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(AuthorRegistered)
```
