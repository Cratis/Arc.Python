```python
# tests/authors/registration/test_registering.py
from cratis_arc import Arc
from cratis_arc_chronicle import Chronicle
from cratis_arc_chronicle.testing import CommandScenario, FakeEventStores

from library.authors import AuthorId, AuthorName
from library.authors.registration import AuthorRegistered, RegisterAuthor


async def test_registering_an_author_that_does_not_exist() -> None:
    arc = Arc("Library", packages=["library.authors.registration"]).use(Chronicle(event_stores=FakeEventStores()))
    scenario = CommandScenario(arc)

    result = await scenario.execute(RegisterAuthor(first_name=AuthorName("J.R.R."), last_name=AuthorName("Tolkien")))

    assert result.is_success
    assert len(scenario.appended_events) == 1
    author_id = result.response
    assert isinstance(author_id, AuthorId)
    scenario.should_have_appended(
        AuthorRegistered(first_name=AuthorName("J.R.R."), last_name=AuthorName("Tolkien")),
        event_source_id=author_id,
    )
```
