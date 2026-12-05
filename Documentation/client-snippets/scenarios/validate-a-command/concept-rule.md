```python
from dataclasses import dataclass

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class AuthorName:
    value: str

    # Runs wherever the concept is read: every command and query argument of this type.
    def __post_init__(self) -> None:
        if not self.value.strip():
            raise ValueError("An author needs a name.")
```
