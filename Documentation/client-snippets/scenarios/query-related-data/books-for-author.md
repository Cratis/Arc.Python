```python
from __future__ import annotations

from cratis_arc import Observable, query, read_model
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import AuthorId
from library.books import BookId, BookTitle


@read_model
class Book(BaseModel):
    id: BookId
    author_id: AuthorId
    title: BookTitle

    @query
    async def books_for_author(author_id: AuthorId, books: Collection[Book]) -> Observable[list[Book]]:
        return await books.observe({"author_id": author_id})
```
