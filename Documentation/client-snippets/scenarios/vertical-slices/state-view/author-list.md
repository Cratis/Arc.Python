```python
# library/authors/listing.py
from __future__ import annotations

from cratis_arc import Observable, query, read_model
from cratis_arc_mongodb import Collection
from cratis_chronicle import ProjectionBuilder, projection
from pydantic import BaseModel

from library.authors import AuthorId, AuthorName
from library.authors.registration import AuthorRegistered


@read_model
class Author(BaseModel):
    id: AuthorId
    first_name: AuthorName
    last_name: AuthorName

    @query
    async def all_authors(collection: Collection[Author]) -> Observable[list[Author]]:
        return await collection.observe()


# Python has no model-bound projection attributes; the projection is a class.
@projection(Author)
class AuthorProjection:
    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(AuthorRegistered)
```
