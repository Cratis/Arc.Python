<!-- Copyright (c) Cratis. All rights reserved. Licensed under the MIT license. See LICENSE file in the project root for full license information. -->
# Tasks: the smallest Arc application

A model-bound command with a validator, snapshot and observable queries, sorting and paging and a concept argument. It runs Arc for Python on its own: no Chronicle, no database, no Docker. Storage is an in-memory service, for demonstration only.

## Run it

From the repository root (Python 3.11+ with `cratis-arc[server]` installed; the repository `.venv` is used when it exists, otherwise `$PYTHON` or `python3`; Node.js 22+ for `test`):

```sh
Samples/Tasks/run.sh            # serves http://127.0.0.1:8001
Samples/Tasks/run.sh test       # slice layout, proxies, specifications and a type check of the proxies
Samples/Tasks/run.sh proxies    # regenerates the TypeScript proxies beside the Python source
```

```sh
curl -X POST http://127.0.0.1:8001/api/tasks/registration/register-task \
  -H 'content-type: application/json' -d '{"id":"9d4c2e8f-5c1f-4c8e-9b59-0a2f3c2f6a11","title":"Plan release"}'
curl 'http://127.0.0.1:8001/api/tasks/listing/all-tasks?sortBy=title&page=0&pageSize=10'
curl -N -H 'accept: text/event-stream' http://127.0.0.1:8001/api/tasks/listing/observe-all-tasks
curl http://127.0.0.1:8001/.cratis/commands
```

There is no UI and no dev mode. The port is `PORT` (default 8001). In Development, `/.cratis/users` and `/.cratis/tenants` list one development user and the default tenant for [Lens](https://github.com/Cratis/Lens).

## Follow the code

```text
features/
├── tasks/
│   ├── task_id.py, task_title.py, tasks.py      shared by both slices: concepts and the in-memory store
│   ├── registration/                            RegisterTask, its validator, RegisterTask.ts and for_register_task/
│   └── listing/                                 TaskItem and its queries, their proxies and for_task_item/
└── identity/                                    the identity details provider behind /.cratis/me
main.py                                          create_app(): services, development users and tenants
```

Specifications live in `for_<subject>/when_<context>.py` next to the code and use `cratis_arc.testing.Scenario`. The `*.ts` files beside the Python modules are generated and committed; `run.sh test` fails when they are stale.
