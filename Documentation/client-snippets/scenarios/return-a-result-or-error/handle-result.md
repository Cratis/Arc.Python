```python
from cratis_arc import Result, ValidationResult, command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import Author, AuthorId, AuthorName


@command
class RegisterAuthor(BaseModel):
    id: AuthorId
    name: AuthorName

    async def handle(self, authors: Collection[Author]) -> Result[AuthorId, ValidationResult]:
        if await authors.count({"name": self.name}):
            return Result.failure(ValidationResult.error("An author with that name is already registered.", ["name"]))

        await authors.insert(Author(id=self.id, name=self.name))
        return Result.success(self.id)
```
