```python
from dataclasses import dataclass

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class AuthorName:
    value: str

    # A ValueError here is a validation error on every command field of this type.
    def __post_init__(self) -> None:
        if not self.value.strip():
            raise ValueError("An author needs a name.")
```
