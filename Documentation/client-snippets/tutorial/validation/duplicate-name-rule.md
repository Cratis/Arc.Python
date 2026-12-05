```python
from cratis_arc import ValidationResult, validator
from cratis_arc_mongodb import Collection

from library.authors import Author
from library.authors.registering import RegisterAuthor


@validator(RegisterAuthor)
async def name_is_unique(command: RegisterAuthor, authors: Collection[Author]) -> ValidationResult | None:
    if await authors.count({"name": command.name}):
        return ValidationResult.error("An author with that name is already registered.", ["name"])
    return None
```
