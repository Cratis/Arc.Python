```python
from cratis_arc import ValidationResult, validator
from cratis_arc_mongodb import Collection

from library.authors import Author
from library.authors.renaming import RenameAuthor


@validator(RenameAuthor)
async def author_can_be_renamed(command: RenameAuthor, authors: Collection[Author]) -> list[ValidationResult]:
    author = await authors.find_by_id(command.id)
    if author is None:
        return [ValidationResult.error("Author does not exist.", ["id"])]
    if command.new_name == author.name:
        return [ValidationResult.error("Choose a different name.", ["new_name"])]
    return []
```
