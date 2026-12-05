#!/usr/bin/env bash
# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Showcase: the Arc showcase pages as vertical slices, with a React web app.
#
# Usage: ./run.sh [start|dev|test|proxies]
#   start    starts MongoDB (docker compose), builds the web app and serves everything on http://127.0.0.1:${PORT:-8002}
#   dev      starts MongoDB, the backend with reload on :${PORT:-8002} and Vite with hot reload on http://127.0.0.1:5174
#   test     checks the slice layout and the committed proxies, runs the specifications and builds the web app.
#            The MongoDB specifications need MONGODB_URL (a replica set) and are skipped without it
#   proxies  regenerates the TypeScript proxies beside the Python source
# MONGODB_URL points at a MongoDB replica set you run yourself; then Docker is not used. Without MongoDB every page
# but the MongoDB one works. Stop MongoDB again with: docker compose -f Samples/Showcase/docker-compose.yml down
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../_common.sh"
cd "$here"
port="${PORT:-8002}"

mongodb() {
  if [ -n "${MONGODB_URL:-}" ]; then return 0; fi
  require_docker "MongoDB"
  docker compose -f "$here/docker-compose.yml" up -d --wait
  export MONGODB_URL="mongodb://127.0.0.1:${MONGODB_PORT:-27017}/?directConnection=true"
}

case "${1:-start}" in
  start)
    mongodb
    npm_ready "$here"
    npm run build
    echo "Showcase on http://127.0.0.1:$port"
    exec "$python" -m uvicorn main:app --host 127.0.0.1 --port "$port"
    ;;
  dev)
    mongodb
    npm_ready "$here"
    "$python" -m uvicorn main:app --host 127.0.0.1 --port "$port" --reload --reload-dir features &
    backend=$!
    trap 'kill "$backend" 2>/dev/null || true' EXIT
    ARC_BACKEND="http://127.0.0.1:$port" npx vite
    ;;
  test)
    check_slices Showcase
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
