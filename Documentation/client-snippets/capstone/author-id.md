```python
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from cratis_arc import concept


# A concept field named `id` is the event source id of the events a command appends.
@concept
@dataclass(frozen=True)
class AuthorId:
    value: UUID

    @staticmethod
    def new() -> AuthorId:
        return AuthorId(uuid4())
```
