# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Result envelopes: ``CommandResult``, ``QueryResult`` and ``ValidationResult``, field for field as the Arc contract."""

from __future__ import annotations

import enum
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from .naming import camel
from .wire import encode

__all__ = [
    "CommandResult",
    "Paging",
    "PagingInfo",
    "QueryResult",
    "Result",
    "Severity",
    "Sorting",
    "SortDirection",
    "ValidationResult",
]

_SAFE_INTEGER = 9_007_199_254_740_991


class Severity(enum.IntEnum):
    """Validation severity; the wire value is the integer."""

    UNKNOWN = 0
    INFORMATION = 1
    WARNING = 2
    ERROR = 3


@dataclass
class ValidationResult:
    """One validation outcome.

    ``reason`` is an open set: ``rule``, ``concurrencyViolation``, ``constraintViolation``, ``validatorFailed``,
    ``dependencyUnavailable``, ``malformedRequest``, ``frameworkFailure``. Clients tolerate values added later.
    """

    message: str
    members: Sequence[str] = ()
    severity: Severity = Severity.ERROR
    state: Any = None
    reason: str = "rule"
    reason_detail: str | None = None
    message_arguments: dict[str, Any] | None = None

    @classmethod
    def error(cls, message: str, members: Sequence[str] = (), **kwargs: Any) -> ValidationResult:
        """An error result for the named members (snake_case or camelCase)."""
        return cls(message=message, members=tuple(members), severity=Severity.ERROR, **kwargs)

    @classmethod
    def warning(cls, message: str, members: Sequence[str] = (), **kwargs: Any) -> ValidationResult:
        return cls(message=message, members=tuple(members), severity=Severity.WARNING, **kwargs)

    @classmethod
    def information(cls, message: str, members: Sequence[str] = (), **kwargs: Any) -> ValidationResult:
        return cls(message=message, members=tuple(members), severity=Severity.INFORMATION, **kwargs)

    def to_wire(self) -> dict[str, Any]:
        wire: dict[str, Any] = {
            "severity": int(self.severity),
            "message": self.message,
            "members": [camel(m) if "_" in m else m for m in self.members],
            "reason": self.reason,
        }
        if self.state is not None:
            wire["state"] = encode(self.state)
        if self.reason_detail is not None:
            wire["reasonDetail"] = self.reason_detail
        arguments = _scalar_arguments(self.message_arguments)
        if arguments:
            wire["messageArguments"] = arguments
        return wire


def _scalar_arguments(arguments: dict[str, Any] | None) -> dict[str, Any] | None:
    if not arguments:
        return None
    result = {}
    for key, value in arguments.items():
        if not isinstance(key, str) or not key:
            continue
        if isinstance(value, bool) or isinstance(value, str):
            result[key] = value
        elif isinstance(value, (int, float)) and -_SAFE_INTEGER <= value <= _SAFE_INTEGER:
            result[key] = value
    return result or None


T = TypeVar("T")
E = TypeVar("E")


@dataclass(frozen=True)
class Result(Generic[T, E]):
    """A value or an error, returned from a command handler.

    ``Result.success(event)`` behaves as returning the event; ``Result.failure(ValidationResult.error(...))`` rejects
    the command with that validation result. This is the Python form of ``Result<TEvent, ValidationResult>``.
    """

    value: T | None = None
    error: E | None = None

    @property
    def is_success(self) -> bool:
        return self.error is None

    @classmethod
    def success(cls, value: T) -> Result[T, E]:
        return cls(value=value)

    @classmethod
    def failure(cls, error: E) -> Result[T, E]:
        return cls(error=error)


@dataclass
class CommandResult:
    """The outcome of a command, shaped as the Arc command result envelope."""

    correlation_id: uuid.UUID = field(default_factory=uuid.uuid4)
    is_authorized: bool = True
    validation_results: list[ValidationResult] = field(default_factory=list)
    exception_messages: list[str] = field(default_factory=list)
    exception_stack_trace: str = ""
    authorization_failure_reason: str = ""
    is_retryable: bool = False
    response: Any = None
    events: list[Any] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.validation_results

    @property
    def has_exceptions(self) -> bool:
        return bool(self.exception_messages)

    @property
    def is_success(self) -> bool:
        return self.is_authorized and self.is_valid and not self.has_exceptions and not self.is_retryable

    def merge(self, other: CommandResult) -> None:
        """Merge the failures of ``other`` into this result."""
        self.is_authorized = self.is_authorized and other.is_authorized
        self.validation_results.extend(other.validation_results)
        self.exception_messages.extend(other.exception_messages)
        if other.exception_stack_trace:
            self.exception_stack_trace = other.exception_stack_trace
        if other.authorization_failure_reason:
            self.authorization_failure_reason = other.authorization_failure_reason
        self.is_retryable = self.is_retryable or other.is_retryable

    @property
    def status(self) -> int:
        return _status(self.is_success, self.is_authorized, self.is_valid, True, self.is_retryable)

    def to_wire(self) -> dict[str, Any]:
        wire: dict[str, Any] = {
            "correlationId": str(self.correlation_id),
            "isAuthorized": self.is_authorized,
            "isValid": self.is_valid,
            "isSuccess": self.is_success,
            "hasExceptions": self.has_exceptions,
            "validationResults": [v.to_wire() for v in self.validation_results],
            "exceptionMessages": list(self.exception_messages),
            "exceptionStackTrace": self.exception_stack_trace,
            "authorizationFailureReason": self.authorization_failure_reason,
            "isRetryable": self.is_retryable,
        }
        if self.is_success and self.response is not None:
            wire["response"] = encode(self.response)
        return wire


class SortDirection(enum.Enum):
    ASCENDING = "asc"
    DESCENDING = "desc"

    @classmethod
    def parse(cls, value: str | None) -> SortDirection | None:
        """Parse ``asc``/``ascending``/``desc``/``descending`` case-insensitively; ``None`` for anything else."""
        if value is None:
            return None
        lowered = value.strip().lower()
        if lowered in ("asc", "ascending"):
            return cls.ASCENDING
        if lowered in ("desc", "descending"):
            return cls.DESCENDING
        return None


@dataclass(frozen=True)
class Paging:
    """The requested page: zero-based ``page`` and ``page_size``. ``page_size`` 0 means not paged."""

    page: int = 0
    page_size: int = 0

    @property
    def is_paged(self) -> bool:
        return self.page_size > 0

    @property
    def skip(self) -> int:
        return self.page * self.page_size


@dataclass(frozen=True)
class Sorting:
    """The requested sort: a wire (camelCase) ``field`` and a direction."""

    field: str = ""
    direction: SortDirection = SortDirection.ASCENDING

    @property
    def is_sorted(self) -> bool:
        return bool(self.field)


@dataclass
class PagingInfo:
    page: int = 0
    size: int = 0
    total_items: int = 0

    @property
    def total_pages(self) -> int:
        return 0 if self.size == 0 else math.ceil(self.total_items / self.size)

    def to_wire(self) -> dict[str, int]:
        return {"page": self.page, "size": self.size, "totalItems": self.total_items, "totalPages": self.total_pages}


@dataclass
class QueryResult:
    """The outcome of a query, shaped as the Arc query result envelope."""

    correlation_id: uuid.UUID = field(default_factory=uuid.uuid4)
    data: Any = None
    is_ready: bool = True
    is_authorized: bool = True
    validation_results: list[ValidationResult] = field(default_factory=list)
    exception_messages: list[str] = field(default_factory=list)
    exception_stack_trace: str = ""
    authorization_failure_reason: str = ""
    is_retryable: bool = False
    paging: PagingInfo = field(default_factory=PagingInfo)
    change_set: dict[str, Any] | None = None

    @property
    def is_valid(self) -> bool:
        return not self.validation_results

    @property
    def has_exceptions(self) -> bool:
        return bool(self.exception_messages)

    @property
    def is_success(self) -> bool:
        return (
            self.is_ready
            and self.is_authorized
            and self.is_valid
            and not self.has_exceptions
            and not self.is_retryable
        )

    @property
    def status(self) -> int:
        return _status(self.is_success, self.is_authorized, self.is_valid, self.is_ready, self.is_retryable)

    def to_wire(self, *, encoded_data: Any = None) -> dict[str, Any]:
        wire: dict[str, Any] = {
            "correlationId": str(self.correlation_id),
            "isReady": self.is_ready,
            "isAuthorized": self.is_authorized,
            "isValid": self.is_valid,
            "isSuccess": self.is_success,
            "hasExceptions": self.has_exceptions,
            "validationResults": [v.to_wire() for v in self.validation_results],
            "exceptionMessages": list(self.exception_messages),
            "exceptionStackTrace": self.exception_stack_trace,
            "authorizationFailureReason": self.authorization_failure_reason,
            "isRetryable": self.is_retryable,
            "paging": self.paging.to_wire(),
        }
        if self.is_success and self.data is not None:
            wire["data"] = encoded_data if encoded_data is not None else encode(self.data)
        if self.change_set is not None:
            wire["changeSet"] = self.change_set
        return wire


def _status(success: bool, authorized: bool, valid: bool, ready: bool, retryable: bool) -> int:
    # Ordered as the contract states: success, 403, 400, 202, 503, 500.
    if success:
        return 200
    if not authorized:
        return 403
    if not valid:
        return 400
    if not ready and not retryable:
        return 202
    if retryable:
        return 503
    return 500
