```python
from cratis_arc import ValidationResult, validator
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from library.authors.registering import RegisterAuthor
from library.db import AuthorRow


@validator(RegisterAuthor)
async def name_is_unique(command: RegisterAuthor, db: AsyncSession) -> ValidationResult | None:
    if await db.scalar(select(exists().where(AuthorRow.name == command.name.value))):
        return ValidationResult.error("An author with that name is already registered.", ["name"])
    return None
```
