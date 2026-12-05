---
title: Validation
description: Validate Arc for Python commands with Pydantic field rules, a validate method and validators, and control warnings with severities and X-Allowed-Severity.
---

Arc for Python validates a command in two layers. Pydantic checks the declared field rules while it binds the request; then the command's `validate` method and any registered validators check the rules that need state or services. Every failure becomes a `ValidationResult` in the [command result](results.md), with a `400` status, and nothing after validation runs.

## Field rules

Declare rules with Pydantic:

```python
from pydantic import BaseModel, Field

from cratis_arc import command


@command
class RegisterProduct(BaseModel):
    sku: str = Field(pattern=r"^[A-Z]{3}-\d{4}$", description="The stock keeping unit.")
    name: str = Field(min_length=2, max_length=80)
    quantity: int = Field(gt=0, le=10_000)
    discount: float = Field(default=0.0, ge=0.0, lt=1.0)
    nickname: str | None = None

    def handle(self) -> None: ...
```

These rules are also generated into the TypeScript proxy's validator, so the browser rejects what the server would without a round trip:

| Pydantic | Generated rule | Server message |
| --- | --- | --- |
| a required field | `notEmpty()` | `<field> is required` |
| `min_length` / `max_length` on a string | `minLength` / `maxLength` | `<field> must be at least/at most <n> characters` |
| `min_length` / `max_length` on a list | | `<field> must have at least/at most <n> items` |
| `gt`, `ge`, `lt`, `le` | `greaterThan`, `greaterThanOrEqual`, `lessThan`, `lessThanOrEqual` | `<field> must be greater than <n>`, and so on |
| `pattern` | `matches` | `<field> is not in the correct format` |

Other Pydantic errors keep Pydantic's message. `members` name the wire path of the field (`price.amount`, `lines[0].quantity`) and `reasonDetail` carries the Pydantic error type. A body that is not a JSON object, or a value that cannot be read as its type, is reason `malformedRequest`.

Query arguments are validated the same way; constrain them with `Annotated[str, Field(min_length=2)]`.

## A `validate` method

```python
from cratis_arc import ValidationResult


@command
class PlaceOrder(BaseModel):
    sku: str
    quantity: int

    def validate(self, catalog: Catalog) -> ValidationResult | None:
        if catalog.price_of(self.sku) is None:
            return ValidationResult.error("No such product", ["sku"])
        return None
```

`validate` may be `async` and may ask for services. It returns:

| Return | Means |
| --- | --- |
| `None`, `True` or an empty list | Valid |
| A `ValidationResult`, or a list of them | Those results |
| A string | One error with that message |
| `False` | One error without a specific message |

A `validate` method that raises fails the command with reason `validatorFailed`, without exposing the exception.

## Registered validators

A validator outside the command, for example in another module of the slice:

```python
from cratis_arc import ValidationResult, validator


@validator(PlaceOrder)
def not_thirteen(command: PlaceOrder) -> ValidationResult | None:
    if command.quantity == 13:
        return ValidationResult.warning("Thirteen is unlucky", ["quantity"])
    return None
```

The command is passed by its type; other parameters are services. Several validators can target the same command, and all of them run after `validate`.

## Severities

`ValidationResult.error`, `.warning` and `.information` create results with severity `3`, `2` and `1`. By default every result blocks the command. A client that sends `X-Allowed-Severity` lets results at or below that severity pass: with `X-Allowed-Severity: 2`, warnings and information are dropped and the command runs. Errors always block, and Arc caps the header at warning, so a client can never let errors through. `@command(treat_warnings_as_errors=True)` keeps warnings blocking whatever the client sends.

## Reasons

Each result has a `reason`, an open set clients tolerate additions to:

| Reason | Comes from |
| --- | --- |
| `rule` | A field rule, `validate`, a validator, or a handler that rejected |
| `malformedRequest` | A body or argument that could not be read |
| `validatorFailed` | A validator that raised |
| `dependencyUnavailable` | A parameter nothing could provide |
| `frameworkFailure` | A returned value nothing handles, or a failed append |
| `constraintViolation`, `concurrencyViolation` | [Chronicle](chronicle.md) |

## Validate without running

`POST <command route>/validate` runs authorization and validation and answers with the same result, without `provide` or `handle`. A generated command's `validate()` calls it from the browser; tests use `Scenario.validate`.

## Related

- [Commands](commands.md) for the order of the pipeline.
- [Results](results.md) for the wire shape of a validation result.
