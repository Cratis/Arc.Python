```python
from cratis_arc import command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import AuthorId
from library.books import Book, BookId, BookTitle


@command
class AddBook(BaseModel):
    author_id: AuthorId
    book_id: BookId
    title: BookTitle

    async def handle(self, books: Collection[Book]) -> None:
        await books.insert(Book(id=self.book_id, author_id=self.author_id, title=self.title))
```
