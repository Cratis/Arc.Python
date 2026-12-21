---
title: Queries
description: Declare read models and queries in Arc for Python, bind query arguments, page and sort results, choose GET or QUERY, and perform queries in process.
---

A query reads. In Arc for Python a query is a function decorated with `@query`, usually in the body of the `@read_model` class it returns. Arc binds its arguments from the request, authorizes the caller, calls it, pages and sorts the result, and answers with the [query result](results.md). A query that returns an `Observable` is an [observable query](observable-queries.md).

## Declare a read model and its queries

```python
from __future__ import annotations

from pydantic import BaseModel

from cratis_arc import query, read_model


@read_model
class Book(BaseModel):
    """A book in the catalog."""

    isbn: str
    title: str
    year: int

    @query
    def all_books() -> list[Book]:
        """Every book."""
        return list(BOOKS)

    @query
    def by_isbn(isbn: str) -> Book | None:
        return next((b for b in BOOKS if b.isbn == isbn), None)
```

- A query function has no `self`: it behaves as a static method of its read model, so `Book.all_books()` also works as a plain call.
- The return annotation decides the result: `list[Book]` is an enumerable query (paged and sorted, `QueryFor<Book[]>` in TypeScript); `Book` or `Book | None` returns one item; a scalar such as `int` or `list[str]` works too.
- A query can be `async`.
- `from __future__ import annotations` lets the queries name the class they are declared in.

A `@query` at module level belongs to the read model its return annotation names. Its full name and route use the module's namespace: `newest()` in `library/books.py` is `Library.Books.Newest` at `/api/books/newest`.

## Arguments and services

Parameters with value types are the query's arguments: `str`, `int`, `float`, `bool`, `UUID`, dates and times, enums, concepts, and lists of them. Every other parameter is resolved as a service, the same way as for [commands](commands.md#ask-for-what-you-need).

```python
@query
def published_between(first: int, last: int | None = None, tags: list[str] | None = None) -> list[Book]: ...
```

| Parameter | Wire name | Required |
| --- | --- | --- |
| `first: int` | `first` | yes |
| `last: int \| None = None` | `last` | no |
| `tags: list[str] \| None = None` | `tags` | no; `?tags=a,b` in a query string |

Names match case-insensitively, by wire (`camelCase`) or Python name. A missing required argument answers `400` with `"<name> is required"`; a value that cannot be read as its type answers `400` with reason `malformedRequest`. Pydantic constraints apply to arguments too: `term: Annotated[str, Field(min_length=2)]`.

## Parameters from the caller's identity

Mark a `str` parameter with `CallerIdentity` and Arc fills it from the verified caller, never from the request. A query that scopes data to its owner needs no argument for it, and a caller cannot ask for someone else's data by sending one.

```python
from typing import Annotated

from cratis_arc import CallerIdentity, query


@query
def my_books(
    owner: Annotated[str, CallerIdentity.ID],
    user_name: Annotated[str, CallerIdentity.USER_NAME],
) -> list[Book]: ...
```

| Marker | Value |
| --- | --- |
| `CallerIdentity.ID` | The `sub` claim of the principal. Never `Principal.id`, which some handlers derive from other claims |
| `CallerIdentity.USER_NAME` | The `preferred_username` claim, else the name of the principal |

- The parameter is not a query argument: it is not read, validated or required, and is not in `/.cratis/queries` or the generated proxies.
- A value sent for it, in any capitalisation, in the query string, a `QUERY` body or a subscription, is dropped. The filters, policies and the query never see it, and the request is not answered with an error.
- A caller that is not authenticated, or has no such claim or a blank one (empty or whitespace-only), is not authorized: `403` with `isAuthorized: false` and an empty `authorizationFailureReason`, before arguments are validated. The query does not run. The same holds on every transport, including the observable ones.
- The parameter must be annotated exactly `Annotated[str, CallerIdentity.X]`; `str | None`, `Optional`, unions, containers and any other form raise `TypeError` when the application is built. So does a name the host reads from the request (`page`, `pageSize`, `sortBy`, `sortDirection`, `waitForFirstResult`, the tenant key). The reserved names are matched case-insensitively, in both snake_case and camelCase, and any name starting with `wait` is reserved too.
- The value is injected exactly as the principal carries it: it is not trimmed. Whitespace only decides whether it is blank, and a blank value counts as missing.

## Routes, names and methods

The route is the read model's namespace after `segments_to_skip`, then the function name in kebab-case: `Book.all_books` in `library/books.py` is `GET /api/books/all-books`, named `Library.Books.Book.AllBooks`. The hubs and `/.cratis/queries` use that fully qualified name.

```python
@query(name="Published", route="/api/books/published", http_method="GET")
def published_between(first: int, last: int | None = None) -> list[Book]: ...
```

| Option | Effect |
| --- | --- |
| `name=` | The query name instead of the PascalCase function name |
| `route=` | An explicit route, kept exactly |
| `http_method=` | `"both"` (default): `GET` and the RFC `QUERY` method; `"GET"`: `GET` only, anything else answers `405` |
| `roles=`, `allow_anonymous=`, `authorize=` | [Authorization](authorization-and-identity.md) for this query, on top of the read model's |

With `GET`, arguments, paging and sorting are query-string values. With `QUERY`, they travel in a JSON body:

```json
{"arguments": {"first": 1900}, "paging": {"page": 0, "pageSize": 20}, "sorting": {"field": "year", "direction": "desc"}}
```

`ArcOptions(query_http_method=False)` turns the `QUERY` method off for the whole application.

Both `GET` and `QUERY` responses carry `Cache-Control: private, no-store` and `Vary: Cookie`, including public queries and the built-in health query. Direct observable streams also keep `no-cache`.

## Paging and sorting

The client asks with `page` (zero-based), `pageSize`, `sortBy` (a wire field name) and `sortDirection` (`asc`, `ascending`, `desc` or `descending`). An unknown direction answers `400`. The result's `paging` reports `page`, `size`, `totalItems` and `totalPages`.

When a query returns a list, Arc sorts and pages it in memory. To page in a database, return an object with an async `page(context)` method returning the items and the total; Arc calls it instead. [MongoDB](mongodb.md)'s `Collection.query()` is such an object.

```python
from cratis_arc import QueryContext


class BookPage:
    async def page(self, context: QueryContext) -> tuple[list[Book], int]:
        start = context.paging.skip
        size = context.paging.page_size or len(BOOKS)
        return BOOKS[start : start + size], len(BOOKS)
```

Keep the query's return annotation as `list[Book]` so the proxy is an enumerable query. A query can also ask for `QueryContext` to read `paging`, `sorting` and the raw `arguments`.

## Authorization

Authorization declared on the read model applies to all its queries, and a query can declare its own. Roles from both are merged into one list, and the caller needs any one of them: below, `overdue` is open to a `Librarian` or an `Admin`, and `all_loans` to a `Librarian` only.

```python
from cratis_arc import roles


@read_model(roles=["Librarian"])
class Loan(BaseModel):
    ...

    @query
    @roles("Admin")
    def overdue() -> list[Loan]: ...

    @query
    def all_loans() -> list[Loan]: ...
```

Put `@read_model` above other class decorators, and `@query` above a query's own `@roles`, `@authorize` or `@allow_anonymous`. See [Authorization and identity](authorization-and-identity.md).

## Query filters

A query filter runs before authorization, for every query. Return a `QueryResult` to answer with it, or `None` to continue:

```python
from cratis_arc import ArcContext, QueryResult
from cratis_arc.descriptors import QueryDescriptor


async def read_only_hours(context: ArcContext, query: QueryDescriptor) -> QueryResult | None:
    return None


arc.add_query_filter(read_only_hours)
```

## Perform in process

```python
result = await arc.perform(Book.by_isbn, isbn="978-0441013593")
result = await arc.perform("Library.Books.Book.AllBooks")
```

`arc.perform` takes the query function or its fully qualified name, and the arguments as keywords. It returns the `QueryResult`; `result.data` holds the Python values. For tests, use [`Scenario.perform`](testing.md), which also takes paging and sorting.

## Related

- [Observable queries](observable-queries.md): snapshots, Server-Sent Events, WebSockets, hubs and change sets.
- [MongoDB](mongodb.md): queries over tenant-aware collections, paged in the database.
- [Results](results.md): the query result envelope and its statuses.
