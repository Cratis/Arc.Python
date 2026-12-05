```python
# library/members/__init__.py
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class MemberId:
    value: UUID

    @staticmethod
    def new() -> MemberId:
        return MemberId(uuid4())


@concept
@dataclass(frozen=True)
class MemberName:
    value: str

    def __post_init__(self) -> None:
        if not self.value.strip():
            raise ValueError("A name is required")
```
