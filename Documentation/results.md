---
title: Results
description: The command and query result envelopes Arc for Python returns, their HTTP statuses, the validation result shape and correlation, field for field.
---

Every command and query in Arc for Python answers with an envelope of the [Arc HTTP contract](/arc/http-contract/), so `@cratis/arc` reads it unchanged. In Python they are the `CommandResult` and `QueryResult` dataclasses; `to_wire()` gives the JSON.

## Command result

```json
{
  "correlationId": "2a2cc170-e062-45a8-b1c2-e61942f42bd4",
  "isAuthorized": true,
  "isValid": true,
  "isSuccess": true,
  "hasExceptions": false,
  "validationResults": [],
  "exceptionMessages": [],
  "exceptionStackTrace": "",
  "authorizationFailureReason": "",
  "isRetryable": false,
  "response": "7247b470-c0ab-4dde-a836-ceb58ffff4a0"
}
```

`response` is present only on success, and only when `handle` returned a response. Events a [Chronicle](chronicle.md) command returns are never part of it.

## Query result

```json
{
  "correlationId": "a05c32ae-0ca1-49c4-a97c-4bcc18e2b6a6",
  "isReady": true,
  "isAuthorized": true,
  "isValid": true,
  "isSuccess": true,
  "hasExceptions": false,
  "validationResults": [],
  "exceptionMessages": [],
  "exceptionStackTrace": "",
  "authorizationFailureReason": "",
  "isRetryable": false,
  "paging": {"page": 0, "size": 10, "totalItems": 1, "totalPages": 1},
  "data": [{"id": "7247b470-c0ab-4dde-a836-ceb58ffff4a0", "name": "Ada Lovelace"}]
}
```

`data` is present only on success. Without paging, `size` is `0` and `totalItems` counts every item. On the hubs, a message may also carry `changeSet`; see [observable queries](observable-queries.md#change-sets).

`notReadyHint` is an optional string present only on a plain-HTTP `202` response when an observable query has not yet produced a result. It explains how to wait using `waitForFirstResult=true` and how to override the default with `waitForFirstResultTimeout=<seconds>`. The field is omitted from all other responses.

## Statuses

The status follows the envelope, checked in this order:

| Status | When |
| --- | --- |
| `200` | `isSuccess` |
| `403` | Not authorized, including availability gates (`authorizationFailureReason` says why) |
| `400` | Validation results |
| `202` | An observable query with no value yet (`isReady: false`) |
| `503` | `isRetryable`: a decision could not be made right now, such as availability with a store down |
| `500` | Exceptions |

Requests that never reach the pipeline answer without an envelope: `401` with `{"message": "Authentication failed."}` when an authentication handler fails the request, `404` for an unknown route and `405` for a known route with the wrong method.

## Validation result

```json
{"severity": 3, "message": "name must be at least 2 characters", "members": ["name"], "reason": "rule", "reasonDetail": "string_too_short"}
```

| Field | |
| --- | --- |
| `severity` | `1` information, `2` warning, `3` error |
| `message` | For people |
| `members` | Wire (camelCase) paths of the fields it is about |
| `reason` | Machine-readable: see [Validation](validation.md#reasons) |
| `reasonDetail` | Optional detail, such as the Pydantic error type or a constraint name |
| `state` | Optional value, encoded to JSON |
| `messageArguments` | Optional; only string, boolean and safe-integer values are kept |

In Python, `ValidationResult.error(message, members, **kwargs)` takes `state`, `reason`, `reason_detail` and `message_arguments`.

## Exceptions

An exception in a handler or query is logged, and the result carries `hasExceptions: true` with a `500`. In Development, `exceptionMessages` holds the exception's message and `exceptionStackTrace` the trace; in any other environment the message is `An error occurred while processing the request.` and the trace is empty, so nothing internal leaks.

## Correlation

The `X-Correlation-ID` request header, when it is a non-zero UUID, becomes the correlation id; otherwise Arc creates one. It is in every envelope and in the response header of the same name. `ArcOptions.correlation_header` renames the header.

## Related

- [Commands](commands.md) and [queries](queries.md).
- The shared [Arc HTTP contract](/arc/http-contract/).
