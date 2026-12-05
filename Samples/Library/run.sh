#!/usr/bin/env bash
# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Library: an event-sourced Arc for Python application on Chronicle, with a React web app.
#
# Usage: ./run.sh [start|dev|test|proxies]
#   start    starts Chronicle (docker compose), builds the web app and serves everything on http://127.0.0.1:${PORT:-8000}
#   dev      starts Chronicle, the backend with reload on :${PORT:-8000} and Vite with hot reload on http://127.0.0.1:5173
#   test     checks the slice layout and the committed proxies, runs the specifications and builds the web app.
#            Commands run against Chronicle's in-memory fakes; the query specifications need MONGODB_URL and the
#            kernel specification CHRONICLE_CONNECTION_STRING, and are skipped without them
#   proxies  regenerates the TypeScript proxies beside the Python source
# CHRONICLE_URL and CHRONICLE_MONGODB_URL point at a kernel you run yourself; then Docker is not used.
# Stop Chronicle again with: docker compose -f Samples/Library/docker-compose.yml down
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../_common.sh"
cd "$here"
port="${PORT:-8000}"

chronicle() {
  if [ -n "${CHRONICLE_URL:-}" ]; then return 0; fi
  require_docker "Chronicle"
  docker compose -f "$here/docker-compose.yml" up -d
  wait_for_port 35000 90 Chronicle
}

case "${1:-start}" in
  start)
    chronicle
    npm_ready "$here"
    npm run build
    echo "Library on http://127.0.0.1:$port"
    exec "$python" -m uvicorn main:app --host 127.0.0.1 --port "$port"
    ;;
  dev)
    chronicle
    npm_ready "$here"
    "$python" -m uvicorn main:app --host 127.0.0.1 --port "$port" --reload --reload-dir features &
    backend=$!
    trap 'kill "$backend" 2>/dev/null || true' EXIT
    ARC_BACKEND="http://127.0.0.1:$port" npx vite
    ;;
  test)
    check_slices Library
    check_proxies
    "$python" -m pytest
    npm_ready "$here"
    npm run build
    ;;
  proxies)
    exec "$python" -m cratis_arc.cli proxies
    ;;
  *) die "Usage: ./run.sh [start|dev|test|proxies]" ;;
esac
