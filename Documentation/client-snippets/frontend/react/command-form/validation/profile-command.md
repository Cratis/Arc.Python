```python
from dataclasses import dataclass

from cratis_arc import command, concept
from pydantic import BaseModel, Field


@concept
@dataclass(frozen=True)
class EmailAddress:
    value: str

    def __post_init__(self) -> None:
        local, _, domain = self.value.partition("@")
        if not local or "." not in domain:
            raise ValueError("Enter a valid email address.")


class ProfileDetails(BaseModel):
    name: str
    email: EmailAddress


@command
class UpdateProfile(BaseModel):
    # Field rules are generated into the TypeScript proxy, so the form checks them before sending.
    name: str = Field(min_length=3, max_length=100)
    email: EmailAddress

    def handle(self) -> ProfileDetails:
        return ProfileDetails(name=self.name, email=self.email)
```
