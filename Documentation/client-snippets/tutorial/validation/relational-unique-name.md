```python
# library/db.py
from uuid import UUID

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class LibraryBase(DeclarativeBase):
    pass


class AuthorRow(LibraryBase):
    __tablename__ = "authors"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
```
