```python
from __future__ import annotations

from cratis_arc import Observable, query, read_model
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import AuthorId, AuthorName


@read_model
class Author(BaseModel):
    id: AuthorId
    name: AuthorName

    # This function is the query — served over HTTP, and live.
    @query
    async def all_authors(authors: Collection[Author]) -> Observable[list[Author]]:
        return await authors.observe()
```
