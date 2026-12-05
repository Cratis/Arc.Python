```python
from __future__ import annotations

from uuid import UUID

from cratis_arc import query, read_model
from cratis_arc_mongodb import Collection
from pydantic import BaseModel


@read_model
class Author(BaseModel):
    id: UUID
    name: str

    @query
    async def all_authors(authors: Collection[Author]) -> list[Author]:
        return await authors.find()
```
