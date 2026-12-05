---
title: Get started
description: Install Arc for Python from GitHub, write a command and a live query, run them with uvicorn, call them with curl, and use the generated proxies in React.
---

This tutorial builds an authors feature: a command that registers an author and a query that lists authors live. You run it with uvicorn, call it with `curl`, generate TypeScript proxies and use them from React. It takes about fifteen minutes.

You need Python 3.11 or later. For the React part you also need Node.js 22.

## Install

The packages are not on PyPI yet. Install the core from GitHub; the `server` extra adds uvicorn.

With pip, in a virtual environment:

```shell
python -m venv .venv
source .venv/bin/activate
pip install "cratis-arc[server] @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc"
```

With uv, in a project:

```shell
uv init library
cd library
uv add "cratis-arc[server] @ git+https://github.com/Cratis/Arc.Python#subdirectory=Source/arc"
```

`uv pip install` takes the same requirement string as pip. With uv, prefix the commands below with `uv run`.

## Write the feature

Create a package `library` with an empty `library/__init__.py`, then `library/authors.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from cratis_arc import Observable, ObservableSubject, command, concept, query, read_model


@concept
@dataclass(frozen=True)
class AuthorId:
    value: UUID


@read_model
class Author(BaseModel):
    """An author in the library."""

    id: AuthorId
    name: str

    @query
    def all_authors() -> list[Author]:
        """Every registered author."""
        return AUTHORS.value

    @query
    def observe_all() -> Observable[list[Author]]:
        """Every registered author, pushed again on each change."""
        return AUTHORS


AUTHORS: ObservableSubject[list[Author]] = ObservableSubject([])


@command
class RegisterAuthor(BaseModel):
    """Registers a new author."""

    name: str = Field(min_length=2, max_length=50)

    def handle(self) -> AuthorId:
        author_id = AuthorId(uuid4())
        AUTHORS.next([*AUTHORS.value, Author(id=author_id, name=self.name)])
        return author_id
```

Four declarations do the work:

- `@concept` makes `AuthorId` a domain type that travels as the UUID it wraps. See [Concepts](concepts.md).
- `@read_model` declares what queries return. Each `@query` function in its body is a query.
- `observe_all` returns an `Observable`, so it is an [observable query](observable-queries.md). An `ObservableSubject` holds the current list and pushes each new one.
- `@command` declares a command. Pydantic checks the `Field` rules when the request is bound; `handle` runs only for a valid command, and what it returns is the response.

The in-memory list keeps the tutorial self-contained. A real application stores read models in [MongoDB](mongodb.md) or builds them with [Chronicle](chronicle.md).

Now create `library/app.py`:

```python
from cratis_arc import Arc

arc = Arc("Library", packages=["library"])
app = arc.asgi()
```

`packages` names the packages Arc imports and serves. `arc.asgi()` is a Starlette application.

## Run it

Check the routes Arc derived from the module path:

```shell
cratis-arc routes --app library.app:arc
```

```text
POST        /api/authors/register-author           Library.Authors.RegisterAuthor
POST        /api/authors/register-author/validate  Library.Authors.RegisterAuthor
GET, QUERY  /api/authors/all-authors               Library.Authors.Author.AllAuthors
GET, QUERY  /api/authors/observe-all               Library.Authors.Author.ObserveAll (observable)
```

The first segment of the namespace (`Library`) is left out of routes; see [Configuration](configuration.md) for `segments_to_skip`. Start the server in Development, which serves the discovery routes without authentication:

```shell
CRATIS_ENVIRONMENT=Development uvicorn library.app:app --reload
```

`cratis-arc serve --app library.app:arc --reload` does the same; it takes the `Arc` object, not the ASGI application.

## Call it

Register an author:

```shell
curl -s -X POST localhost:8000/api/authors/register-author \
  -H 'content-type: application/json' -d '{"name": "Ada Lovelace"}'
```

```json
{"correlationId":"…","isAuthorized":true,"isValid":true,"isSuccess":true,"hasExceptions":false,
 "validationResults":[],"exceptionMessages":[],"exceptionStackTrace":"","authorizationFailureReason":"",
 "isRetryable":false,"response":"7247b470-c0ab-4dde-a836-ceb58ffff4a0"}
```

A name of one letter answers `400` with a validation result for the `name` member:

```json
{"severity":3,"message":"name must be at least 2 characters","members":["name"],"reason":"rule","reasonDetail":"string_too_short"}
```

List the authors, a page at a time, sorted:

```shell
curl -s 'localhost:8000/api/authors/all-authors?page=0&pageSize=10&sortBy=name&sortDirection=desc'
```

Watch them live over Server-Sent Events, then register another author from a second terminal:

```shell
curl -N -H 'Accept: text/event-stream' localhost:8000/api/authors/observe-all
```

Every registration pushes a new `data:` frame with the whole list. [Results](results.md) explains the envelopes.

## Generate proxies

Tell the CLI where your application and the React source are, in `pyproject.toml`:

```toml
[tool.cratis-arc]
app = "library.app:arc"
proxies = "frontend/src/api"
```

```shell
cratis-arc proxies
```

```text
Wrote Authors/AllAuthors.ts
Wrote Authors/Author.ts
Wrote Authors/ObserveAll.ts
Wrote Authors/RegisterAuthor.ts
Wrote Authors/index.ts
5 written, 0 unchanged, 0 removed in …/frontend/src/api
```

Run it again whenever a command or query changes. `cratis-arc build` runs it together with the other build steps. See [Proxy generation and the CLI](proxy-generation.md).

## Use them in React

In a Vite React app in `frontend`, install the Arc client packages and forward Arc's routes to uvicorn:

```shell
npm install @cratis/arc @cratis/arc.react @cratis/fundamentals reflect-metadata
```

```typescript
// frontend/vite.config.ts
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

export default defineConfig({
    plugins: [react()],
    server: {
        proxy: {
            '/api': { target: 'http://localhost:8000', ws: true },
            '/.cratis': { target: 'http://localhost:8000', ws: true }
        }
    }
});
```

Wrap the app in `<Arc>`, then use the generated hooks:

```tsx
// frontend/src/main.tsx
import 'reflect-metadata';
import { createRoot } from 'react-dom/client';
import { Arc } from '@cratis/arc.react';
import { Authors } from './Authors';

createRoot(document.getElementById('root')!).render(
    <Arc>
        <Authors />
    </Arc>
);
```

```tsx
// frontend/src/Authors.tsx
import { ObserveAll, RegisterAuthor } from './api/Authors';

export const Authors = () => {
    const [authors] = ObserveAll.use();
    const [register, setValues] = RegisterAuthor.use({ name: '' });

    const submit = async () => {
        const result = await register.execute();
        if (result.isSuccess) setValues({ name: '' });
    };

    return <main>
        <input value={register.name} onChange={e => setValues({ name: e.target.value })} />
        <button onClick={() => void submit()}>Register</button>
        <ul>{authors.data.map(author => <li key={String(author.id)}>{author.name}</li>)}</ul>
    </main>;
};
```

`RegisterAuthor.use()` returns the command and a setter; `execute()` checks the generated validator in the browser before it posts. `ObserveAll.use()` subscribes through the Server-Sent Events hub that `<Arc>` uses by default, and re-renders each time the server pushes the list. Register an author with `curl` and it appears in the browser too.

## Next steps

- [Commands](commands.md): `validate`, `provide`, results that reject, and responses.
- [Queries](queries.md) and [observable queries](observable-queries.md).
- [Authorization and identity](authorization-and-identity.md) before you deploy: outside Development, discovery routes need an authenticated caller.
- [Testing](testing.md): run the same command and query in a test without HTTP.
