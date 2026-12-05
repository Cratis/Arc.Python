---
title: Testing
description: Test Arc for Python commands and queries in process through the real pipelines with Scenario, Chronicle commands with CommandScenario, and MongoDB code.
---

Arc for Python runs commands and queries in process through the same pipelines as HTTP: availability, filters, authorization, binding, validation, `provide` and `handle`. A test needs no server, and what passes in a test passes over HTTP. The examples use pytest with `pytest-asyncio` in auto mode.

## Commands and queries

`cratis_arc.testing.Scenario` runs commands and queries of an application as a caller, in a tenant:

```python
import pytest

from cratis_arc import Arc
from cratis_arc.testing import Scenario

from library.authors import AUTHORS, Author, RegisterAuthor


@pytest.fixture
def scenario() -> Scenario:
    AUTHORS.next([])
    return Scenario(Arc("Library", packages=["library"]))


async def test_registers_an_author(scenario: Scenario) -> None:
    result = await scenario.execute(RegisterAuthor(name="Ada Lovelace"))

    assert result.is_success
    authors = await scenario.perform(Author.all_authors)
    assert [a.name for a in authors.data] == ["Ada Lovelace"]


async def test_refuses_a_short_name(scenario: Scenario) -> None:
    result = await scenario.validate(RegisterAuthor.model_construct(name="A"))

    assert not result.is_valid
    assert result.validation_results[0].members == ("name",)
```

| Method | |
| --- | --- |
| `execute(command)` | Runs the command through the whole pipeline and returns its `CommandResult` |
| `validate(command)` | Runs authorization and validation only, like `POST <route>/validate` |
| `perform(query, page=, page_size=, sort_by=, sort_direction=, **arguments)` | Performs a query, given as its function (`Author.all_authors`) or full name; arguments by their Python names |
| `as_user(principal)`, `in_tenant(tenant_id)` | The same scenario, as another caller or in another tenant |
| `context()` | The `ArcContext` the scenario runs in, to resolve services |

The command goes through a JSON round trip, as over HTTP, so build an invalid one with `model_construct`; the constructor would refuse it. For an observable query, `perform` returns the current value, with `is_ready` false before the first one.

Without a principal the caller is anonymous, and without a tenant it is `Default`. `user()` builds an authenticated principal:

```python
from cratis_arc.testing import user


async def test_as_a_user_in_a_tenant(scenario: Scenario) -> None:
    as_ada = scenario.as_user(user("u1", "Ada", roles=["Admin"])).in_tenant("acme")
    result = await as_ada.execute(RegisterAuthor(name="Ada"))
    assert result.is_success
```

`user(id="test-user", name="Test User", roles=(), claims=())` takes claims as `(type, value)` pairs.

Paging and sorting work as they do over HTTP:

```python
page = await scenario.perform(Author.all_authors, page=0, page_size=2, sort_by="name")
assert page.paging.total_items == 3
```

## Over HTTP

To test what the frontend sees (statuses, headers, the wire shape), use Starlette's test client on `arc.asgi()`. The `with` block runs the startup and shutdown callbacks:

```python
from starlette.testclient import TestClient


def test_over_http() -> None:
    arc = Arc("Library", packages=["library"])
    with TestClient(arc.asgi()) as client:
        response = client.post("/api/authors/register-author", json={"name": "Ada"})
    assert response.status_code == 200
```

## Commands that append events

`cratis_arc_chronicle.testing` runs commands against in-memory event stores, with no kernel:

```python
from cratis_arc_chronicle import Chronicle
from cratis_arc_chronicle.testing import CommandScenario, FakeEventStores

stores = FakeEventStores()
stores.unique("unique-isbn", BookAdded, "isbn")
arc = Arc("Library", packages=["library"]).use(Chronicle(event_stores=stores))

scenario = CommandScenario(arc)
scenario.given(book_id, BookAdded(title="Dune", isbn="978-0441013593"))
scenario.given_read_model(BookLoans, book_id, BookLoans(title="Dune"))
await scenario.execute(BorrowBook(book_id=book_id, borrower="ada"))
scenario.should_have_appended(BookBorrowed(borrower="ada"), event_source_id=book_id)
```

| Member | |
| --- | --- |
| `CommandScenario(arc, principal=, tenant_id=, event_stores=)` | Points the application's Chronicle extension at fake stores, new ones by default |
| `given(event_source_id, *events)` | Events that already happened |
| `given_read_model(read_model, key, instance)` | The read model instance a command reads for `key` |
| `execute(command)` | Runs the command; `appended` and `appended_events` hold what it appended |
| `should_have_appended(expected, event_source_id=None)` | `expected` is an event, an event type or a predicate |
| `should_not_have_appended(expected=None)` | Nothing like `expected`, or nothing at all |
| `should_have_constraint_violation(name=None)` | Refused by a unique constraint |
| `should_have_concurrency_violation()` | Refused because the event source changed since it was read |

`FakeEventStores` records each append with its correlation id, causation and identity, and checks unique constraints (`unique(name, event_type, property)`) and concurrency scopes. `fail_next_append("...")` makes the next append fail as a kernel error would. Reactors, reducers and projections do not run against it. See [Chronicle](chronicle.md#testing).

## MongoDB

`cratis_arc_mongodb.testing` helps tests that need a real MongoDB server give each run databases of their own:

```python
import pytest

from cratis_arc_mongodb import MongoDB
from cratis_arc_mongodb.testing import drop_databases, is_available, mongodb_url, unique_database


@pytest.fixture
async def mongodb():
    url = mongodb_url()
    if not url or not is_available(url):
        pytest.skip("MONGODB_URL is not set or nothing answers there")
    extension = MongoDB(url=url, database=unique_database("library"))
    yield extension
    await drop_databases(extension, tenants=["acme"])
    await extension.close()
```

| Helper | |
| --- | --- |
| `mongodb_url()` | The `MONGODB_URL` environment variable, or `None` |
| `is_available(url, timeout=0.5)` | Whether anything answers on the first host |
| `unique_database(prefix)` | `<prefix>_<random>` |
| `drop_databases(mongodb, tenants=())` | Drops the default tenant's database and those of `tenants` |

Observable queries over MongoDB need a replica set; a single `mongod --replSet rs0` after `rs.initiate()` is enough.

## Related

- [Contributing](contributing.md) for running this repository's own test suites.
- [Results](results.md) for the fields a result carries.
