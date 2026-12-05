```python
# tests/authors/test_registering_a_new_author.py
from uuid import uuid4

from cratis_arc import Arc
from cratis_arc_chronicle import Chronicle
from cratis_arc_chronicle.testing import CommandScenario, FakeEventStores

from library.authoring import AuthorRegistered, RegisterAuthor


async def test_registering_a_new_author() -> None:
    author_id = uuid4()
    arc = Arc("Library", packages=["library.authoring"]).use(Chronicle(event_stores=FakeEventStores()))
    scenario = CommandScenario(arc)

    result = await scenario.execute(RegisterAuthor(author_id=author_id, name="Jane Austen"))

    assert result.is_success
    scenario.should_have_appended(lambda event: event.name == "Jane Austen", event_source_id=author_id)
    scenario.should_have_appended(AuthorRegistered)
```
