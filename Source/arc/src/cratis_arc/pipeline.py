# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The command and query pipelines, independent of HTTP.

Command: availability → filters → authorization → binding and validation → provide → handle → response values.
Query: availability → filters → authorization → argument binding and validation → perform → paging and sorting.
"""

from __future__ import annotations

import inspect
import logging
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import TypeAdapter, ValidationError

from .caller_identity import lacks_caller_identity, resolve_caller_identity, without_caller_identity
from .context import (
    ArcContext,
    QueryContext,
    mask_command_scope,
    reset_current_context,
    set_current_context,
    unmask_command_scope,
)
from .descriptors import CommandDescriptor, QueryDescriptor
from .observable import Observable, as_observable
from .responses import CommandContext, is_handled_type
from .results import CommandResult, QueryResult, Result, Severity, SortDirection, ValidationResult
from .services import UnresolvedDependencyError, invoke
from .validation import from_pydantic_errors, normalize_results, validators_for
from .wire import bind as bind_wire
from .wire import encode

if TYPE_CHECKING:
    from .application import Arc

__all__ = [
    "AvailabilityGate",
    "CommandFilter",
    "CommandPipeline",
    "PageableSource",
    "QueryExecution",
    "QueryFilter",
    "QueryPipeline",
]

logger = logging.getLogger("cratis_arc")


class AvailabilityGate(Protocol):
    """Decides whether a part exists for the caller, before anything else runs.

    Return ``None`` when available; a ``CommandResult``/``QueryResult``-compatible denial otherwise (use
    :func:`denied` or :func:`retryable`).
    """

    async def __call__(
        self, context: ArcContext, descriptor: CommandDescriptor | QueryDescriptor, arguments: dict[str, Any]
    ) -> GateOutcome | None: ...


@dataclass(frozen=True)
class GateOutcome:
    """A closed gate: not authorized with a reason, or a retryable error."""

    reason: str = "NotAvailable"
    retryable: bool = False
    message: str = ""


CommandFilter = Callable[[CommandContext], Awaitable[CommandResult | None]]
"""A cross-cutting step before authorization; return a result to stop the command."""

QueryFilter = Callable[[ArcContext, QueryDescriptor], Awaitable[QueryResult | None]]
"""A cross-cutting step before a query's authorization; return a result to stop the query."""


class PageableSource(Protocol):
    """A query result that pages and sorts itself, such as a database cursor."""

    async def page(self, context: QueryContext) -> tuple[list[Any], int]: ...


def _exception_result(arc: Arc, error: BaseException) -> tuple[list[str], str]:
    logger.exception("Arc operation failed", exc_info=error)
    if arc.options.is_development:
        return [str(error) or type(error).__name__], "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        )
    return ["An error occurred while processing the request."], ""


def _filter_severity(results: list[ValidationResult], context: ArcContext, treat_warnings_as_errors: bool) -> list:
    allowed = context.allowed_severity
    if allowed is None:
        return results
    allowed = min(allowed, int(Severity.WARNING))
    kept = []
    for result in results:
        if result.severity == Severity.ERROR:
            kept.append(result)
        elif treat_warnings_as_errors and result.severity == Severity.WARNING:
            kept.append(result)
        elif int(result.severity) > allowed:
            kept.append(result)
    return kept


class CommandPipeline:
    """Runs commands for an :class:`~cratis_arc.Arc` application."""

    def __init__(self, arc: Arc) -> None:
        self.arc = arc

    def bind(self, descriptor: CommandDescriptor, payload: Any) -> tuple[Any, list[ValidationResult]]:
        """Bind a JSON payload to a command instance, or return the validation results that prevent it."""
        if not isinstance(payload, dict):
            return None, [ValidationResult.error("The request body must be a JSON object", reason="malformedRequest")]
        data = bind_wire(descriptor.type, payload)
        try:
            if hasattr(descriptor.type, "model_validate"):
                return descriptor.type.model_validate(data), []  # type: ignore[attr-defined]
            return TypeAdapter(descriptor.type).validate_python(data), []
        except ValidationError as error:
            return None, from_pydantic_errors(error.errors())  # type: ignore[arg-type]

    async def execute(
        self, descriptor: CommandDescriptor, payload: Any, context: ArcContext, *, validate_only: bool = False
    ) -> CommandResult:
        token = set_current_context(context)
        result = CommandResult(correlation_id=context.correlation_id)
        try:
            return await self._execute(descriptor, payload, context, result, validate_only)
        except UnresolvedDependencyError as error:
            logger.warning("Command dependency unavailable: %s", error)
            result.validation_results.append(
                ValidationResult.error("A dependency of the command is not available", reason="dependencyUnavailable")
            )
            result.response = None
            return result
        except Exception as error:  # noqa: BLE001
            messages, stack = _exception_result(self.arc, error)
            result.exception_messages.extend(messages)
            result.exception_stack_trace = stack
            result.response = None
            return result
        finally:
            reset_current_context(token)

    async def _execute(
        self,
        descriptor: CommandDescriptor,
        payload: Any,
        context: ArcContext,
        result: CommandResult,
        validate_only: bool,
    ) -> CommandResult:
        arguments = payload if isinstance(payload, dict) else {}
        gate = await self.arc.gate(context, descriptor, arguments)
        if gate is not None:
            _apply_gate(result, gate)
            return result

        command_context = CommandContext(command=None, descriptor=descriptor, context=context)
        for command_filter in self.arc.command_filters:
            outcome = await command_filter(command_context)
            if outcome is not None:
                outcome.correlation_id = context.correlation_id
                return outcome

        decision = await self.arc.authorize(context, descriptor.authorization, descriptor.full_name, payload)
        if not decision.allowed:
            result.is_authorized = False
            result.authorization_failure_reason = decision.reason
            return result

        command, binding_errors = self.bind(descriptor, payload)
        if binding_errors:
            result.validation_results.extend(binding_errors)
            return result
        command_context.command = command

        validation = await self._validate(descriptor, command_context)
        validation = _filter_severity(validation, context, descriptor.options.treat_warnings_as_errors)
        if validation:
            result.validation_results.extend(validation)
            return result
        if validate_only:
            return result

        by_type: dict[Any, Any] = {descriptor.type: command, CommandContext: command_context}
        if descriptor.has_provide:
            provided = await invoke(command.provide, context, by_type=by_type, command=command_context)
            rejection = _rejection(provided)
            if rejection:
                result.validation_results.extend(rejection)
                return result
            if isinstance(provided, Result):
                provided = provided.value
            if isinstance(provided, tuple):
                for item in provided:
                    by_type[type(item)] = item
            elif provided is not None:
                by_type[type(provided)] = provided
            command_context.items["provided"] = provided

        returned = await invoke(command.handle, context, by_type=by_type, command=command_context)
        await self._handle_returned(command_context, returned, result)
        if not result.is_success:
            result.response = None
        return result

    async def _validate(self, descriptor: CommandDescriptor, command_context: CommandContext) -> list:
        command = command_context.command
        results: list[ValidationResult] = []
        owner = next((k for k in type(command).__mro__ if "validate" in k.__dict__), None)
        if owner is not None and owner is not _pydantic_base() and owner is not object:
            results.extend(await self._run_validator(command.validate, command_context, {descriptor.type: command}))
        for function in validators_for(descriptor.type):
            results.extend(await self._run_validator(function, command_context, {descriptor.type: command}))
        return results

    async def _run_validator(
        self, function: Callable[..., Any], command_context: CommandContext, by_type: dict
    ) -> list:
        try:
            return normalize_results(
                await invoke(function, command_context.context, by_type=by_type, command=command_context)
            )
        except UnresolvedDependencyError:
            raise
        except Exception as error:  # noqa: BLE001
            logger.exception("A validator failed", exc_info=error)
            return [ValidationResult.error("Validation could not be completed", reason="validatorFailed")]

    async def _handle_returned(self, command_context: CommandContext, returned: Any, result: CommandResult) -> None:
        rejection = _rejection(returned)
        if rejection:
            result.validation_results.extend(rejection)
            return
        if isinstance(returned, Result):
            returned = returned.value

        values: list[Any]
        if isinstance(returned, tuple):
            values = list(returned)
        elif isinstance(returned, list) and returned and all(self._claimed(command_context, v) for v in returned):
            values = list(returned)
        else:
            values = [returned] if returned is not None else []

        handled: dict[int, list[Any]] = {}
        response: Any = None
        for value in values:
            handler_index = self._handler_for(command_context, value)
            if handler_index is not None:
                handled.setdefault(handler_index, []).append(value)
            elif is_handled_type(type(value)):
                result.validation_results.append(
                    ValidationResult.error(
                        f"Nothing handles a returned '{type(value).__name__}'; is the integration configured?",
                        reason="frameworkFailure",
                    )
                )
                return
            elif response is None:
                response = value

        command_context.values = [v for vs in handled.values() for v in vs]
        command_context.response = response
        for index, claimed in handled.items():
            outcome = await self.arc.response_handlers[index].handle(command_context, claimed)
            if outcome is not None:
                result.merge(outcome)
                if not result.is_success:
                    return
        result.events = command_context.values
        result.response = response

    def _claimed(self, command_context: CommandContext, value: Any) -> bool:
        return self._handler_for(command_context, value) is not None

    def _handler_for(self, command_context: CommandContext, value: Any) -> int | None:
        for index, handler in enumerate(self.arc.response_handlers):
            if handler.can_handle(command_context, value):
                return index
        return None


def _pydantic_base() -> Any:
    from pydantic import BaseModel

    return BaseModel


def _rejection(value: Any) -> list[ValidationResult]:
    if isinstance(value, ValidationResult):
        return [value]
    if isinstance(value, Result) and not value.is_success:
        error = value.error
        results = normalize_results(error)
        return results or [ValidationResult.error(str(error))]
    return []


def _apply_gate(result: CommandResult | QueryResult, gate: GateOutcome) -> None:
    if gate.retryable:
        result.is_retryable = True
        result.exception_messages.append(gate.message or "Availability could not be decided. Try again later.")
    else:
        result.is_authorized = False
        result.authorization_failure_reason = gate.reason


@dataclass
class QueryExecution:
    """A performed query: a plain result, or an observable stream for the host to serve."""

    result: QueryResult
    observable: Observable[Any] | None = None
    context: ArcContext | None = None
    descriptor: QueryDescriptor | None = None
    caller_identity_refused: bool = False
    """Set when the query was refused because the caller lacks the identity it asks for."""

    def emission(self, value: Any) -> QueryResult:
        """The query result for one value the stream emitted, with paging and sorting applied."""
        assert self.context is not None
        result = QueryResult(correlation_id=self.context.correlation_id)
        query_context = self.context.query or QueryContext()
        data, total = apply_paging_and_sorting(value, query_context)
        result.data = data
        result.paging.page = query_context.paging.page
        result.paging.size = query_context.paging.page_size
        result.paging.total_items = total
        return result


class QueryPipeline:
    """Performs queries for an :class:`~cratis_arc.Arc` application."""

    def __init__(self, arc: Arc) -> None:
        self.arc = arc

    def bind_arguments(
        self, descriptor: QueryDescriptor, arguments: dict[str, Any]
    ) -> tuple[dict[str, Any], list[ValidationResult]]:
        """Convert wire arguments to the declared parameter types, matching names case-insensitively."""
        by_name = {p.wire_name.lower(): p for p in descriptor.parameters}
        by_name.update({p.name.lower(): p for p in descriptor.parameters})
        bound: dict[str, Any] = {}
        errors: list[ValidationResult] = []
        for key, raw in arguments.items():
            parameter = by_name.get(str(key).lower())
            if parameter is None:
                continue
            if raw is None or raw == "":
                if not parameter.required:
                    bound[parameter.name] = None
                continue
            value = raw
            if parameter.shape.kind == "list" and isinstance(raw, str):
                value = [v for v in raw.split(",") if v != ""]
            try:
                adapter = TypeAdapter(parameter.annotation)
                if isinstance(value, str) and parameter.shape.kind != "string":
                    try:
                        bound[parameter.name] = adapter.validate_strings(value)
                    except ValidationError:
                        bound[parameter.name] = adapter.validate_python(value)
                else:
                    bound[parameter.name] = adapter.validate_python(value)
            except (ValidationError, ValueError, TypeError):
                errors.append(
                    ValidationResult.error(
                        f"The value of '{parameter.wire_name}' could not be read",
                        [parameter.wire_name],
                        reason="malformedRequest",
                    )
                )
        for parameter in descriptor.parameters:
            if parameter.required and parameter.name not in bound:
                errors.append(ValidationResult.error(f"{parameter.wire_name} is required", [parameter.wire_name]))
        return bound, errors

    async def perform(
        self, descriptor: QueryDescriptor, arguments: dict[str, Any], context: ArcContext
    ) -> QueryExecution:
        token = set_current_context(context)
        # A query is never a command, also when it is performed from inside a command handler.
        command_token = mask_command_scope()
        result = QueryResult(correlation_id=context.correlation_id)
        execution = QueryExecution(result=result, context=context, descriptor=descriptor)
        if context.query is None:
            context.query = QueryContext()
        arguments = without_caller_identity(arguments, descriptor.caller_identity)
        context.query.arguments = dict(arguments)
        try:
            if lacks_caller_identity(descriptor, context.principal):
                result.is_authorized = False
                execution.caller_identity_refused = True
                return execution
            gate = await self.arc.gate(context, descriptor, arguments)
            if gate is not None:
                _apply_gate(result, gate)
                return execution
            for query_filter in self.arc.query_filters:
                outcome = await query_filter(context, descriptor)
                if outcome is not None:
                    outcome.correlation_id = context.correlation_id
                    execution.result = outcome
                    return execution
            decision = await self.arc.authorize(
                context, descriptor.authorization, descriptor.fully_qualified_name, None
            )
            if not decision.allowed:
                result.is_authorized = False
                result.authorization_failure_reason = decision.reason
                return execution

            injected: dict[str, Any] = {}
            for caller in descriptor.caller_identity:
                value = resolve_caller_identity(context.principal, caller.part)
                if value is None:
                    result.is_authorized = False
                    execution.caller_identity_refused = True
                    return execution
                injected[caller.name] = value

            bound, errors = self.bind_arguments(descriptor, arguments)
            if errors:
                result.validation_results.extend(errors)
                return execution
            bound.update(injected)
            returned = await invoke(descriptor.function, context, provided=bound)
            observable = (
                as_observable(returned) if descriptor.is_observable or isinstance(returned, Observable) else None
            )
            if observable is not None:
                execution.observable = observable
                current = observable.current()
                from .observable import NOT_READY

                if current is NOT_READY:
                    result.is_ready = False
                else:
                    execution.result = execution.emission(current)
                return execution

            if hasattr(returned, "page") and inspect.iscoroutinefunction(returned.page):
                items, total = await returned.page(context.query)
                result.data = items
                result.paging.total_items = total
            else:
                data, total = apply_paging_and_sorting(returned, context.query)
                result.data = data
                result.paging.total_items = total
            result.paging.page = context.query.paging.page
            result.paging.size = context.query.paging.page_size
            return execution
        except UnresolvedDependencyError as error:
            logger.warning("Query dependency unavailable: %s", error)
            result.validation_results.append(
                ValidationResult.error("A dependency of the query is not available", reason="dependencyUnavailable")
            )
            return execution
        except Exception as error:  # noqa: BLE001
            messages, stack = _exception_result(self.arc, error)
            result.exception_messages.extend(messages)
            result.exception_stack_trace = stack
            return execution
        finally:
            unmask_command_scope(command_token)
            reset_current_context(token)


def _sort_key(item: Any, field: str) -> Any:
    from .naming import snake

    value: Any
    if isinstance(item, dict):
        value = item.get(field, item.get(snake(field)))
    else:
        value = getattr(item, snake(field), getattr(item, field, None))
    if value is None:
        return (0, "")
    try:
        encoded = encode(value)
    except Exception:  # noqa: BLE001
        encoded = str(value)
    return (1, encoded if isinstance(encoded, (int, float, str)) else str(encoded))


def apply_paging_and_sorting(value: Any, query: QueryContext | None) -> tuple[Any, int]:
    """Sort and page a list in memory; other values pass through. Returns the data and the total item count."""
    if not isinstance(value, (list, tuple)):
        if value is None:
            return None, 0
        return value, 1
    items = list(value)
    total = len(items)
    if query is None:
        return items, total
    if query.sorting.is_sorted:
        items.sort(
            key=lambda item: _sort_key(item, query.sorting.field),
            reverse=query.sorting.direction == SortDirection.DESCENDING,
        )
    if query.paging.is_paged:
        items = items[query.paging.skip : query.paging.skip + query.paging.page_size]
    return items, total
