```python
from cratis_arc import command
from pydantic import BaseModel, Field

from library.authors import AuthorId


@command
class RegisterAuthor(BaseModel):
    id: AuthorId
    # Rules on fields run on the server, and are generated into the TypeScript proxy for the browser.
    name: str = Field(min_length=1, max_length=200)

    def handle(self) -> None:
        # Register the author, as before.
        return None
```
