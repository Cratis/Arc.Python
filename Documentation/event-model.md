---
title: Event model
description: See the event model of an Arc for Python application in the explorer at /.cratis/event-model, build it with cratis-arc build, and add events from integrations.
---

Arc for Python draws the event model of an application from its code: its modules, features and slices, with their commands, events, read models, queries and reactions. The explorer at `/.cratis/event-model` answers on the same routes as the explorer of Arc on .NET, and every document comes with its Screenplay source.

## How slices are found

Artifacts are grouped into slices by their namespace after `ArcOptions.segments_to_skip`, the rule that also gives the routes and the proxy folders. A slice is one of three kinds:

| Kind | Holds |
| --- | --- |
| State change | A command and the events its `handle` returns |
| State view | A read model, its queries, and the events it is built from |
| Automation | A reactor: the events it reacts to and the events it records |

The events of a command come from the return annotation of `handle`: an event, `list[E]`, a tuple, `Result[E, ...]` or a union. A type counts as an event when a response value handler claims it, as the [Chronicle](chronicle.md) integration does for its events, or when an integration contributed it.

The Chronicle integration also contributes event type ids, reactors, projections and reducers. Without it, declare the events a read model is built from on the read model:

```python
@read_model(consumes=[AuthorRegistered, AuthorRenamed])
class Author(BaseModel): ...
```

## Open the explorer

The explorer is served when `ArcOptions.event_model` is true. Left at `None`, it is served in Development only. With `ArcOptions.introspection=False` it is never served. Outside Development it is a discovery route, so an anonymous caller gets `401`; see [Introspection and Lens](introspection.md).

```bash
CRATIS_ENVIRONMENT=Development uvicorn library.app:app
# open http://localhost:8000/.cratis/event-model/
```

| Route | Returns |
| --- | --- |
| `/.cratis/event-model/` | The explorer |
| `/.cratis/event-model/hierarchy` | The catalog of documents |
| `/.cratis/event-model/documents/<project>/<document>/model` | One document's model, as JSON |
| `/.cratis/event-model/documents/<project>/<document>/source` | Its Screenplay source |

In Development, when nothing was built, the explorer computes the model on request. In any other environment it serves only the model that was built, so nothing is analyzed in production.

The explorer UI ships inside the package. In a source checkout, build it once with `npm ci && npm run build` in `Source/event_model_viewer`; until then the explorer page says so.

## Build the event model

The `event-model` step of `cratis-arc build` writes the model where it ships with the application: `event_model/` in `ArcOptions.metadata_directory`, or else in `.cratis/` inside the application's first package.

```bash
cratis-arc build --step event-model
```

```text
library/.cratis/event_model/
  catalog.json
  library.model.json
  library.screenplay
  library.Books.Borrowing.model.json
  library.Books.Borrowing.screenplay
  ...
```

Files whose content did not change are left alone, and files of slices that no longer exist are removed. Commit the folder, or build it in your image, so production serves it.

From code, `write_event_model(arc, output=None, strict=None)` from `cratis_arc.event_model` does the same and returns the folder, the files written and the problems found.

### Problems and strict mode

Building checks that the model is complete, and reports each gap by slice:

- a state change whose command appends no events;
- a view without a read model, or one that consumes no events;
- an automation that reacts to no event, or records none;
- an event consumed that no slice produces, or consumed before it is produced.

The problems are returned and shown, and the model is still written. With `ArcOptions.event_model_strict=True`, or `strict=True`, an incomplete model raises `EventModelError` and nothing is written, so a build fails until the model is complete.

## Contribute to the model

An integration that knows more about events adds it with a contributor, called each time the model is built:

```python
from cratis_arc.event_model import (
    EventModelContribution,
    EventTypeContribution,
    ProjectionContribution,
    ReactorContribution,
    add_contributor,
)


def contribute(arc: Arc) -> EventModelContribution:
    return EventModelContribution(
        event_types=[EventTypeContribution(AuthorRegistered, id="author-registered")],
        reactors=[ReactorContribution(NotifyAuthor, handles=(AuthorRegistered,), emits=(AuthorNotified,))],
        projections=[ProjectionContribution(AuthorProjection, read_model=Author, consumes=(AuthorRegistered,))],
    )


add_contributor(arc, contribute)
```

| Contribution | Adds |
| --- | --- |
| `event_types` | Event classes with their ids, tags and schema |
| `reactors` | The events a reactor handles and emits; a reactor in the slice of a command is drawn as an automation that runs it |
| `projections` | Projections and reducers (`kind="reducer"`) with the read model they build and the events they consume |
| `appends` | Events a command appends that its `handle` annotation does not name, by command type |

## Related

- [Proxy generation](proxy-generation.md#build-steps) for `cratis-arc build` and its other steps.
- [Configuration](configuration.md) for `event_model`, `event_model_strict` and `metadata_directory`.
- [Chronicle](chronicle.md), which contributes its events, reactors and projections.
