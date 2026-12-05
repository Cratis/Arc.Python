```python
from typing import Protocol

from cratis_arc import ValidationResult, validator

from myapp.profiles import EmailAddress, UpdateProfile


class ProfileDirectory(Protocol):
    async def is_email_allowed(self, email: EmailAddress) -> bool: ...


# The length rules on `name` are Field rules, so the browser runs them too; this one needs the server.
@validator(UpdateProfile)
async def email_is_allowed(command: UpdateProfile, profiles: ProfileDirectory) -> ValidationResult | None:
    if not await profiles.is_email_allowed(command.email):
        return ValidationResult.error("This email cannot be used for this profile.", ["email"])
    return None
```
