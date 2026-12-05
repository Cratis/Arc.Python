```python
from typing import Protocol

from cratis_arc import ValidationResult, validator

from library.authors import AuthorName
from library.authors.registering import RegisterAuthor


class AuthorsCatalog(Protocol):
    async def is_registered(self, name: AuthorName) -> bool: ...


# RegisterAuthor carries `name: AuthorName` with its own rules; this one needs a service.
@validator(RegisterAuthor)
async def name_is_not_registered(command: RegisterAuthor, authors: AuthorsCatalog) -> ValidationResult | None:
    if await authors.is_registered(command.name):
        return ValidationResult.error("An author with that name is already registered.", ["name"])
    return None
```
