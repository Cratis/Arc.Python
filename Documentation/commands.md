---
title: Commands
description: Declare Arc commands as Pydantic models or dataclasses with handle, validate and provide, return responses or rejections, and set their routes in Python.
---

A command is an intent to change state: register an author, borrow a book. In Arc for Python a command is a Pydantic model (or a dataclass) decorated with `@command` that has a `handle` method. Arc binds the request body to it, validates it, authorizes the caller, runs `handle` and answers with the [command result](results.md).

## Declare a command

```python
from pydantic import BaseModel, Field

from cratis_arc import command


@command
class RegisterAuthor(BaseModel):
    """Registers a new author."""

    name: str = Field(min_length=2, max_length=50)

    def handle(self) -> AuthorId:
        author_id = AuthorId(uuid4())
        ...
        return author_id
```

- The fields are the payload. The wire format is camelCase JSON: `first_name` is `firstName` on the wire and in TypeScript.
- The class docstring's first paragraph is the documentation summary in `/.cratis/commands` and the generated proxy.
- `handle` may be `async`.

## The pipeline

Every command, over HTTP or in process, runs the same steps in this order. The first step that fails decides the result.

| Step | Fails with |
| --- | --- |
| [Availability](availability.md) gates | `403`, reason `NotAvailable` or `Suspended`; `503` when it cannot be decided |
| Command filters | whatever result the filter returns |
| [Authorization](authorization-and-identity.md) | `403` |
| Binding the JSON body, and Pydantic's field rules | `400` |
| `validate` and registered [validators](validation.md) | `400` |
| `provide` | `400` when it rejects |
| `handle` | `400` when it rejects; `500` when it raises |
| Response value handlers (such as Chronicle appending events) | depends on the handler |

## What `handle` returns

| Return | Result |
| --- | --- |
| A value (a model, a concept, a `UUID`, a string, a list) | Success; the value is the `response` |
| `None` | Success, without a response |
| `Result.success(value)` | Success; `value` is handled as if returned directly |
| `Result.failure(ValidationResult.error(...))` | Rejected: `400` with that validation result |
| A `ValidationResult` | Rejected: `400` |
| An event (with the [Chronicle](chronicle.md) integration) | Appended to the event log; never part of the response |

Reject with a `Result` when the state does not allow the command:

```python
from cratis_arc import Result, ValidationResult, command


@command
class PlaceOrder(BaseModel):
    sku: str = Field(pattern=r"^[A-Z]{3}-\d{4}$")
    quantity: int = Field(gt=0, le=100)

    def handle(self, price: float) -> Result[OrderId, ValidationResult]:
        if price * self.quantity > 500:
            return Result.failure(ValidationResult.error("Orders over 500 need approval", ["quantity"]))
        order_id = OrderId(uuid4())
        ...
        return Result.success(order_id)
```

`members` take the Python (`snake_case`) or wire (`camelCase`) name; the result always carries the wire name. The response type of the generated proxy comes from the return annotation. A handler annotated `Result[T, ValidationResult]` still responds with the value on the wire, but its proxy declares no response type yet; see [Limits and gaps](limits-and-gaps.md).

## Ask for what you need

`handle`, `validate`, `provide`, validators and policies declare what they need as annotated parameters, and Arc resolves each one by its type:

- `ArcContext`: the operation's correlation id, tenant, principal, headers and items.
- `Principal`, `QueryContext`, `Services` and `Arc`.
- Anything registered in `arc.services` or resolved by an integration, such as `Collection[Author]` from [MongoDB](mongodb.md). See [Services](dependency-injection.md).
- What `provide` returned, by type.

```python
@command
class PlaceOrder(BaseModel):
    ...

    def handle(self, price: float, context: ArcContext) -> Result[OrderId, ValidationResult]: ...
```

A parameter nothing provides fails the command with reason `dependencyUnavailable`, unless it has a default.

## Validate

Rules on fields (`Field(min_length=2)`) run when the body is bound, and are generated into the proxy so the browser checks them first. Rules that need state go in a `validate` method, which can ask for services:

```python
@command
class PlaceOrder(BaseModel):
    sku: str = Field(pattern=r"^[A-Z]{3}-\d{4}$")
    quantity: int = Field(gt=0, le=100)

    def validate(self, catalog: Catalog) -> ValidationResult | None:
        if catalog.price_of(self.sku) is None:
            return ValidationResult.error("No such product", ["sku"])
        return None
```

[Validation](validation.md) covers what `validate` may return, separate validators, warnings and severities.

## Provide

`provide` loads what `handle` needs, after validation, so `handle` stays a decision. It can ask for services; what it returns is offered to `handle` by type. Return a tuple to offer several values.

```python
@command
class PlaceOrder(BaseModel):
    ...

    def provide(self, catalog: Catalog) -> float:
        return catalog.price_of(self.sku)

    def handle(self, price: float) -> Result[OrderId, ValidationResult]: ...
```

`provide` rejects the command the same way `handle` does: return a `ValidationResult` or `Result.failure(...)`.

## Dataclass commands

A dataclass works as a command. Its fields are bound and validated by Pydantic in the same way:

```python
from dataclasses import dataclass


@command
@dataclass
class PlaceBook:
    shelf: str
    title: str

    def handle(self) -> str:
        return f"{self.title} placed on {self.shelf}"
```

## Routes and names

The route is `/<route_prefix>/<namespace after segments_to_skip, kebab-case>/<command name, kebab-case>`. The namespace is the module path in PascalCase. When the last module is the snake_case form of the class (`register_author.py` holding `RegisterAuthor`), it is dropped, so one file per command and one module per slice give the same namespace.

| Declared in | Full name | Route |
| --- | --- | --- |
| `library/authors.py` | `Library.Authors.RegisterAuthor` | `/api/authors/register-author` |
| `library/authors/registration/register_author.py` | `Library.Authors.Registration.RegisterAuthor` | `/api/authors/registration/register-author` |

Every command also answers `POST <route>/validate`, which runs authorization and validation without `provide` or `handle`. Two artifacts that resolve to the same route fail the application at startup.

`@command` takes options:

| Option | Effect |
| --- | --- |
| `route="/api/shelving/place"` | An explicit route, kept exactly |
| `namespace="Library.Shelving"` | A namespace instead of the module path |
| `id="register-author"` | A stable id for the structure and the event model |
| `roles=[...]`, `allow_anonymous=True`, `authorize=policy` | [Authorization](authorization-and-identity.md) |
| `treat_warnings_as_errors=True` | Warnings block the command even when the client allows them |
| `event_source_id="book"` | The field the Chronicle integration appends events for |

`@roles`, `@authorize` and `@allow_anonymous` apply whether they are written above or below `@command`. Put `@command` above `@dataclass` when the command is a dataclass.

## Command filters

A filter runs before authorization for every command. Return a `CommandResult` to stop the command with it, or `None` to continue:

```python
from cratis_arc import CommandContext, CommandResult


async def maintenance(command: CommandContext) -> CommandResult | None:
    if command.context.headers.get("x-maintenance") == "on":
        result = CommandResult()
        result.exception_messages.append("Down for maintenance")
        return result
    return None


arc.add_command_filter(maintenance)
```

Header names in `context.headers` are lowercase.

## Execute in process

Jobs, imports and tests run a command through the whole pipeline with `arc.execute`. It returns the `CommandResult`:

```python
result = await arc.execute(RegisterAuthor(name="Ada"))
result = await arc.execute(RegisterAuthor(name="Ada"), arc.context(principal=admin, tenant_id="acme"))
```

The command is encoded to its wire form and bound again, exactly as an HTTP body is. For tests, [Testing](testing.md) has `Scenario`.

## Related

- [Validation](validation.md) and [results](results.md).
- [Chronicle](chronicle.md) for commands that append events.
- The shared [Arc HTTP contract](/arc/http-contract/) for the command endpoints.
