```python
# tests/test_recording_an_author.py
from cratis_arc import Arc
from cratis_arc.testing import Scenario

from library.authors import AuthorId, AuthorName
from library.authors.recording import AuthorRegistration, RecordAuthor


class RecordingRegistration:
    def __init__(self) -> None:
        self.registered: list[tuple[AuthorId, AuthorName]] = []

    async def register(self, id: AuthorId, name: AuthorName) -> None:
        self.registered.append((id, name))


async def test_recording_an_author() -> None:
    registration = RecordingRegistration()
    arc = Arc("Library", packages=["library.authors.recording"])
    arc.services.add_singleton(AuthorRegistration, registration)
    author_id, name = AuthorId.new(), AuthorName("Ada Lovelace")

    result = await Scenario(arc).execute(RecordAuthor(id=author_id, name=name))

    assert result.is_success
    assert registration.registered == [(author_id, name)]
```
