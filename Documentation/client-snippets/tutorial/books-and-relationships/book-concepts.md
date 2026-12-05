```python
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class BookId:
    value: UUID

    @staticmethod
    def new() -> BookId:
        return BookId(uuid4())


@concept
@dataclass(frozen=True)
class BookTitle:
    value: str
```
