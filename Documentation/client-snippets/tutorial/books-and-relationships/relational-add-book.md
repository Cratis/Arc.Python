```python
from cratis_arc import command
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from library.authors import AuthorId
from library.books import BookId, BookTitle
from library.db import BookRow


# Arc for Python has no relational integration: register a SQLAlchemy session per operation,
# arc.services.add_scoped(AsyncSession, factory=sessions), and take it as a parameter.
@command
class AddBook(BaseModel):
    author_id: AuthorId
    book_id: BookId
    title: BookTitle

    async def handle(self, db: AsyncSession) -> None:
        db.add(BookRow(id=self.book_id.value, author_id=self.author_id.value, title=self.title.value))
        await db.commit()
```
