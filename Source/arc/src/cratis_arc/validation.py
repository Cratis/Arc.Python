# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Validation: Pydantic field rules, a command's own ``validate`` method, and registered validators.

Rules declared on fields (``Field(min_length=2)``) are checked by Pydantic when the command is bound, and are
also generated into the TypeScript proxy so the browser checks them first. Rules that need state or services go
in a ``validate`` method or a validator::

    @command
    class RegisterAuthor(BaseModel):
        name: str = Field(min_length=2)

        async def validate(self, authors: Collection[Author]) -> list[ValidationResult]:
            if await authors.find_one({"name": self.name}):
                return [ValidationResult.error("An author with that name exists", ["name"])]
            return []
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, TypeVar

from .naming import camel
from .results import ValidationResult

__all__ = ["from_pydantic_errors", "normalize_results", "validator"]

C = TypeVar("C", bound=type)

# Pydantic error types that mean the request could not be read as the declared type, rather than that a rule
# rejected a well-formed value.
_MALFORMED_TYPES = {
    "model_type",
    "model_attributes_type",
    "dict_type",
    "list_type",
    "json_invalid",
    "json_type",
    "dataclass_type",
    "is_instance_of",
}
_PARSING_SUFFIXES = ("_parsing", "_type")

_MESSAGES = {
    "missing": "{field} is required",
    "string_too_short": "{field} must be at least {min_length} characters",
    "string_too_long": "{field} must be at most {max_length} characters",
    "too_short": "{field} must have at least {min_length} items",
    "too_long": "{field} must have at most {max_length} items",
    "greater_than": "{field} must be greater than {gt}",
    "greater_than_equal": "{field} must be greater than or equal to {ge}",
    "less_than": "{field} must be less than {lt}",
    "less_than_equal": "{field} must be less than or equal to {le}",
    "string_pattern_mismatch": "{field} is not in the correct format",
}


def _member(loc: tuple[Any, ...]) -> str:
    parts: list[str] = []
    for part in loc:
        if isinstance(part, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{part}]"
            continue
        parts.append(camel(str(part)))
    return ".".join(parts)


def from_pydantic_errors(errors: Iterable[dict[str, Any]]) -> list[ValidationResult]:
    """Convert Pydantic validation errors to Arc validation results."""
    results: list[ValidationResult] = []
    for error in errors:
        error_type = str(error.get("type", ""))
        member = _member(tuple(error.get("loc", ())))
        context = error.get("ctx") or {}
        malformed = error_type in _MALFORMED_TYPES or (
            error_type.endswith(_PARSING_SUFFIXES) and error_type not in ("missing",)
        )
        if malformed:
            results.append(
                ValidationResult.error(
                    f"The value of '{member}' could not be read" if member else "The request could not be read",
                    [member] if member else [],
                    reason="malformedRequest",
                )
            )
            continue
        template = _MESSAGES.get(error_type)
        label = member or "value"
        if template is not None:
            try:
                message = template.format(field=label, **{k: v for k, v in context.items() if k != "field"})
            except (KeyError, IndexError):
                message = str(error.get("msg", "Invalid value"))
        else:
            message = str(error.get("msg", "Invalid value"))
            if message.startswith("Value error, "):
                message = message[len("Value error, ") :]
        results.append(ValidationResult.error(message, [member] if member else [], reason_detail=error_type))
    return results


def normalize_results(value: Any) -> list[ValidationResult]:
    """Turn what a ``validate`` method or validator returned into a list of results.

    ``None``, ``True`` and an empty list mean valid; a string is one error; ``False`` is an error without a message.
    """
    if value is None or value is True:
        return []
    if value is False:
        return [ValidationResult.error("The command is not valid")]
    if isinstance(value, ValidationResult):
        return [value]
    if isinstance(value, str):
        return [ValidationResult.error(value)]
    if isinstance(value, Iterable):
        results: list[ValidationResult] = []
        for item in value:
            results.extend(normalize_results(item))
        return results
    return []


_VALIDATORS: dict[type, list[Callable[..., Any]]] = {}


def validator(target: type) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a function that validates a command or query argument type, with services injected::

    @validator(RegisterAuthor)
    async def unique_name(command: RegisterAuthor, authors: Collection[Author]) -> ValidationResult | None: ...
    """

    def decorate(function: Callable[..., Any]) -> Callable[..., Any]:
        _VALIDATORS.setdefault(target, []).append(function)
        return function

    return decorate


def validators_for(target: type) -> list[Callable[..., Any]]:
    return list(_VALIDATORS.get(target, []))
