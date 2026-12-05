<!-- Copyright (c) Cratis. All rights reserved. Licensed under the MIT license. See LICENSE file in the project root for full license information. -->
# Library: an event-sourced Arc application on Chronicle

Authors and books of a lending library. Commands append events to [Chronicle](https://github.com/Cratis/Chronicle) through `cratis-arc-chronicle`; a unique constraint keeps author names unique; projections and a reducer build read models; the librarian role guards registration; a **Plus** audience gates borrowing through Arc availability; and live lists update in a React app on Cratis Components and generated proxies. The Chronicle integration of Arc for Python is experimental.

## Run it

From the repository root (Python 3.11+ with `cratis-arc[server]`, `cratis-arc-chronicle` and `cratis-arc-mongodb`; Node.js 22+; Docker for Chronicle):

```sh
Samples/Library/run.sh          # starts Chronicle, builds the web app, serves everything on http://127.0.0.1:8000
Samples/Library/run.sh dev      # Chronicle, the backend on :8000 and Vite with hot reload on http://127.0.0.1:5173
Samples/Library/run.sh test     # slice layout, proxies, specifications and the web build
Samples/Library/run.sh proxies  # regenerates the TypeScript proxies
```

`run.sh` starts `cratis/chronicle:latest-development` with `docker compose -f Samples/Library/docker-compose.yml up -d --force-recreate`, so every start runs a new kernel process; the events and read models are kept in the container's volumes. A development kernel accepts the registration of the Python Chronicle client once per kernel process: a second one, such as a restart of the backend against the same kernel, is refused with `Access to the System event store requires administrator privileges`. For the same reason `dev` does not reload the backend on changes; restart `run.sh dev` instead. Stop Chronicle with `docker compose -f Samples/Library/docker-compose.yml down`, and add `-v` to clear its data. The development image bundles the MongoDB that Chronicle projects read models into, published on `127.0.0.1:27017` (`CHRONICLE_MONGODB_PORT` moves it). To use your own kernel, set `CHRONICLE_URL` (default `chronicle://localhost:35000`) and `CHRONICLE_MONGODB_URL` (default `mongodb://localhost:27017/?directConnection=true`); Docker is then not used.

The user picker in the app signs in as one of three synthetic development users with a cookie:

| User | Roles | Plus | Can |
| --- | --- | --- | --- |
| Ada | `Librarian` | yes | register authors and add books, borrow and return |
| Grace | | yes | borrow and return |
| Bob | | no | browse; borrowing shows as unavailable |

## How the read side works

Chronicle projects `Author`, `Book` and the `BookLoan` reducer into its MongoDB (database `library`, collections named after the read models). The queries read those collections with `cratis-arc-mongodb`, and the live lists are MongoDB change streams, because the Python Chronicle client does not yet observe read models. `BorrowBook` and `ReturnBook` receive the `BookLoan` read model in their handler and reject a loan that is not possible.

## Follow the code

```text
features/
├── authors/
│   ├── author_id.py
│   ├── registration/   RegisterAuthor, AuthorRegistered, the unique-author-name constraint, the form
│   └── listing/        Author, its projection and queries, the catalog page
├── books/
│   ├── book_id.py
│   ├── registration/   AddBook, BookAdded, its validator, the form
│   ├── listing/        Book, its projection and live query, the shelf
│   └── borrowing/      BorrowBook (Plus only), ReturnBook, the BookLoan reducer, the loan button
├── identity/           the identity details provider behind /.cratis/me
└── for_library/        the end-to-end specification against a running kernel
web/                    the shell: index.html, App.tsx with the user picker
main.py, cookie_identity.py, spa.py   host wiring, cookie-to-header identity, serving web/dist
```

## Specifications

Command specifications run against Chronicle's in-memory fakes (`cratis_arc_chronicle.testing.CommandScenario`) and need nothing running. The query specifications need MongoDB (`MONGODB_URL`, a replica set), and `features/for_library/when_running_on_a_kernel.py` needs a development kernel (`CHRONICLE_CONNECTION_STRING` and `CHRONICLE_MONGODB_URL`) that holds no data yet, so run `docker compose -f Samples/Library/docker-compose.yml down -v` first; without them they are skipped. It runs in a tenant of its own, a namespace of the `library` event store.

```sh
CHRONICLE_CONNECTION_STRING=chronicle://localhost:35000 \
CHRONICLE_MONGODB_URL='mongodb://127.0.0.1:27017/?directConnection=true' \
MONGODB_URL='mongodb://127.0.0.1:27017/?directConnection=true' Samples/Library/run.sh test
```
