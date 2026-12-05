```python
from cratis_arc import command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from library.authors import Author, AuthorId, AuthorName


@command
class RenameAuthor(BaseModel):
    id: AuthorId
    new_name: AuthorName

    # Arc for Python does not load a MongoDB read model by key into handle(); read it from the collection.
    # The validator has already rejected an id with no author.
    async def handle(self, authors: Collection[Author]) -> None:
        author = await authors.find_by_id(self.id)
        if author is not None:
            await authors.replace(author.model_copy(update={"name": self.new_name}))
```
