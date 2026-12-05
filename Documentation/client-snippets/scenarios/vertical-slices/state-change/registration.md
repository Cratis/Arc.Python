```python
# library/authors/registration.py
from dataclasses import dataclass

from cratis_arc import ValidationResult, command
from cratis_chronicle import event_type
from pydantic import BaseModel

from library.authors import AuthorId, AuthorName


@event_type
@dataclass
class AuthorRegistered:
    """Records an author's registration with their first and last names."""

    first_name: AuthorName
    last_name: AuthorName


@command
class RegisterAuthor(BaseModel):
    first_name: AuthorName
    last_name: AuthorName

    def validate(self) -> list[ValidationResult]:
        results = []
        if not self.first_name.value.strip():
            results.append(ValidationResult.error("First name is required", ["first_name"]))
        if not self.last_name.value.strip():
            results.append(ValidationResult.error("Last name is required", ["last_name"]))
        return results

    def provide(self) -> AuthorId:
        return AuthorId.new()

    # The AuthorId returned beside the event is its event source id, and the command's response.
    def handle(self, author_id: AuthorId) -> tuple[AuthorId, AuthorRegistered]:
        return author_id, AuthorRegistered(self.first_name, self.last_name)
```
