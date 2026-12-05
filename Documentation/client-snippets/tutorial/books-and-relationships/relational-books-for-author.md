```python
from __future__ import annotations

from cratis_arc import query, read_model
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from library.authors import AuthorId
from library.books import BookId, BookTitle
from library.db import BookRow


@read_model
class Book(BaseModel):
    id: BookId
    author_id: AuthorId
    title: BookTitle

    # Arc for Python cannot observe a relational database, so this query returns a snapshot, not a live result.
    @query
    async def books_for_author(author_id: AuthorId, db: AsyncSession) -> list[Book]:
        rows = await db.scalars(select(BookRow).where(BookRow.author_id == author_id.value))
        return [Book(id=BookId(row.id), author_id=AuthorId(row.author_id), title=BookTitle(row.title)) for row in rows]
```
