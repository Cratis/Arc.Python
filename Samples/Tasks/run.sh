#!/usr/bin/env bash
# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Tasks: the smallest Arc for Python application (no database, no Chronicle, no Docker).
#
# Usage: ./run.sh [start|test|proxies]
#   start    serves the API on http://127.0.0.1:${PORT:-8001} (the default; Tasks has no UI)
#   test     checks the slice layout and the committed proxies, runs the specifications and type-checks the proxies
#   proxies  regenerates the TypeScript proxies beside the Python source
# Requires Python 3.11+ with cratis-arc installed (the repository .venv is used when present); Node.js 22+ for test.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../_common.sh"
cd "$here"

case "${1:-start}" in
  start)
    port="${PORT:-8001}"
    echo "Tasks listening on http://127.0.0.1:$port  (try: curl http://127.0.0.1:$port/api/tasks/listing/all-tasks)"
    exec "$python" -m cratis_arc.cli serve --host 127.0.0.1 --port "$port"
    ;;
  test)
    check_slices Tasks
    check_proxies
    "$python" -m pytest
    npm_ready "$here"
    npm run build
    ;;
  proxies)
    exec "$python" -m cratis_arc.cli proxies
    ;;
  *) die "Usage: ./run.sh [start|test|proxies]" ;;
esac
