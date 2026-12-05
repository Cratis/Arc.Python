```python
# library/authors/registration.py (continued)
from cratis_chronicle import ConstraintBuilder, constraint

from library.authors.registration import AuthorRegistered


# The Python client takes no custom message: a violation is reported as `constraintViolation`
# with the constraint's name as `reasonDetail`.
@constraint
class UniqueAuthorName:
    def define(self, builder: ConstraintBuilder) -> None:
        builder.unique("UniqueAuthorName").on(AuthorRegistered, "first_name", "last_name")
```
