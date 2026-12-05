---
title: Concepts
description: Declare domain value types with @concept in Arc for Python so an AuthorId travels as its UUID on the wire, in MongoDB, in Chronicle and in TypeScript.
---

A concept is a domain value type that wraps one primitive: an `AuthorId` that is a UUID, an `Isbn` that is a string. It keeps an author id from being passed where a book id belongs, while it travels everywhere as the plain value. It is the Python counterpart of `ConceptAs<T>` in Arc on .NET, with the same shape as the `@concept` of the Chronicle for Python client, so one type works in both.

## Declare a concept

A concept is a frozen dataclass with exactly one field, named `value`:

```python
from dataclasses import dataclass
from uuid import UUID

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class AuthorId:
    value: UUID


@concept
@dataclass(frozen=True)
class Isbn:
    value: str
```

`@concept` raises `TypeError` for anything else. `str(author_id)` is the string of the value.

## Use it anywhere

A concept works as a field of a command, a read model or a nested model, as a query argument, and as a response:

```python
@command
class BorrowBook(BaseModel):
    book: Isbn
    borrower: AuthorId

    def handle(self) -> None: ...


@query
def by_isbn(isbn: Isbn) -> Book | None: ...
```

| Where | An `AuthorId` is |
| --- | --- |
| JSON on the wire | the UUID string; binding also accepts `{"value": ...}` |
| JSON schemas (`/.cratis/commands`, `/.cratis/queries`) | the schema of the UUID |
| Generated TypeScript | `Guid`, the type of the primitive |
| [MongoDB](mongodb.md) | the stored UUID |
| [Chronicle](chronicle.md) | an event source id, when it is the command's key or its `id` field |

Validation of the primitive applies: a value that is not a UUID answers `400` with reason `malformedRequest`.

`is_concept(AuthorId)` tells whether a type is a concept, whether it was declared with this decorator or Chronicle's.

## Related

- [Commands](commands.md) and [queries](queries.md).
- [Proxy generation](proxy-generation.md#type-mapping) for the TypeScript of each primitive.
