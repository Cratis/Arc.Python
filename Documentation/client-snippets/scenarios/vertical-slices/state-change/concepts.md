```python
# library/authors/__init__.py
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from cratis_arc import concept


# A concept used as a command's key, or returned beside its events, is the event source id.
@concept
@dataclass(frozen=True)
class AuthorId:
    value: UUID

    @staticmethod
    def new() -> AuthorId:
        return AuthorId(uuid4())


@concept
@dataclass(frozen=True)
class AuthorName:
    value: str

    def __post_init__(self) -> None:
        if not self.value.strip():
            raise ValueError("A name is required")
```
