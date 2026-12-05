```python
from __future__ import annotations

from cratis_arc import command, query, read_model
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from library.authors import AuthorId, AuthorName
from library.db import AuthorRow


# Arc for Python has no relational integration: register a SQLAlchemy session per operation,
# arc.services.add_scoped(AsyncSession, factory=sessions), and take it as a parameter.
@command
class RegisterAuthor(BaseModel):
    id: AuthorId
    name: AuthorName

    async def handle(self, db: AsyncSession) -> None:
        db.add(AuthorRow(id=self.id.value, name=self.name.value))
        await db.commit()


@read_model
class Author(BaseModel):
    id: AuthorId
    name: AuthorName

    # Arc for Python cannot observe a relational database, so this query returns a snapshot, not a live result.
    @query
    async def all_authors(db: AsyncSession) -> list[Author]:
        rows = await db.scalars(select(AuthorRow))
        return [Author(id=AuthorId(row.id), name=AuthorName(row.name)) for row in rows]
```
