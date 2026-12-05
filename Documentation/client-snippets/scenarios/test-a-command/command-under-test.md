```python
# library/authors/recording.py
from typing import Protocol

from cratis_arc import ValidationResult, command
from pydantic import BaseModel

from library.authors import AuthorId, AuthorName


class AuthorRegistration(Protocol):
    async def register(self, id: AuthorId, name: AuthorName) -> None: ...


@command
class RecordAuthor(BaseModel):
    id: AuthorId
    name: AuthorName

    def validate(self) -> list[ValidationResult]:
        if not self.name.value.strip():
            return [ValidationResult.error("The name is required", ["name"])]
        return []

    async def handle(self, registration: AuthorRegistration) -> None:
        await registration.register(self.id, self.name)
```
