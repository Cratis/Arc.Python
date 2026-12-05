---
title: Samples
description: The runnable samples of Arc for Python in its repository, from a database-free task list to an event-sourced library on Chronicle with a React frontend.
---

The [Arc for Python repository](https://github.com/Cratis/Arc.Python) has runnable samples under `Samples/`. Each has a `run.sh` that serves it, runs its tests or regenerates its proxies, and each is laid out in vertical slices: one folder per feature and slice, with the command or read model, its proxies beside it, and its specifications in `for_<subject>/when_<context>.py`.

## Tasks

`Samples/Tasks` is the smallest Arc application: a command with a validator, snapshot and observable queries, sorting, paging and a concept argument. It needs no database and no Docker; storage is an in-memory service.

```bash
Samples/Tasks/run.sh            # serves http://127.0.0.1:8001
Samples/Tasks/run.sh test       # slice layout, proxies, specifications and a type check of the proxies
Samples/Tasks/run.sh proxies    # regenerates the TypeScript proxies beside the Python source
```

Start here to see the [commands](commands.md), [queries](queries.md) and [observable queries](observable-queries.md) of Arc for Python on their own.

## Library

`Samples/Library` is an event-sourced lending library on Chronicle with a React frontend on Cratis Components and generated proxies:

- commands append events through the [Chronicle integration](chronicle.md), and a unique constraint keeps author names unique;
- projections and a reducer build read models into MongoDB, which the queries read and observe through [MongoDB](mongodb.md) change streams;
- a `Librarian` role guards registration, and a **Plus** audience gates borrowing through [availability](availability.md);
- `BorrowBook` receives the `BookLoan` read model in its handler and rejects a loan that is not possible;
- specifications use `CommandScenario` against in-memory event stores; see [Testing](testing.md).

```bash
Samples/Library/run.sh          # starts Chronicle in Docker, builds the web app, serves http://127.0.0.1:8000
Samples/Library/run.sh dev      # backend with reload on :8000 and Vite on http://127.0.0.1:5173
Samples/Library/run.sh test     # slice layout, proxies, specifications and the web build
```

It needs Docker for the Chronicle development image, or `CHRONICLE_URL` and `CHRONICLE_MONGODB_URL` pointing at your own kernel. Its `README.md` lists the development users to sign in as.

## Showcase

`Samples/Showcase` is a collection of slices that exercise one capability each: observable collections, change streams, live feeds, query paging and sorting, authentication and cross-cutting authorization. It is being written; read its slices as examples, and follow the repository for when it can be run.

## Related

- [Get started](get-started.md) to build an application from nothing.
- [Contributing](contributing.md) for the repository layout.
