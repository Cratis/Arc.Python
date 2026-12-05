```python
from cratis_chronicle import ProjectionBuilder, projection

from library.authors.listing import Author
from library.authors.registration import AuthorRegistered


@projection(Author)
class AuthorProjection:
    def define(self, builder: ProjectionBuilder) -> None:
        builder.from_(AuthorRegistered)
```
