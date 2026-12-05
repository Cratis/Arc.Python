```python
# library/members/registration.py (continued)
from cratis_chronicle import ConstraintBuilder, constraint

from library.members.registration import MemberRegistered


# The Python client takes no custom message: a violation is reported as `constraintViolation`
# with the constraint's name as `reasonDetail`.
@constraint
class UniqueMemberName:
    def define(self, builder: ConstraintBuilder) -> None:
        builder.unique("UniqueMemberName").on(MemberRegistered, "first_name", "last_name")
```
