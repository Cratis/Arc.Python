```python
from cratis_arc import ValidationResult, command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import Author, AuthorId, AuthorName


@command
class RenameAuthor(BaseModel):
    id: AuthorId
    new_name: AuthorName

    # Arc for Python does not load a MongoDB read model by key into handle(); read it from the collection.
    async def handle(self, authors: Collection[Author]) -> ValidationResult | None:
        author = await authors.find_by_id(self.id)
        if author is None:
            return ValidationResult.error("Author does not exist.", ["id"])
        await authors.replace(author.model_copy(update={"name": self.new_name}))
        return None
```
