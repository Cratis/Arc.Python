#!/usr/bin/env bash
# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.
#
# Starts a single-node MongoDB replica set (rs0) for local runs and the integration tests, then prints the URL:
#
#   eval "$(Source/arc_mongodb/scripts/start-mongo.sh)"      # exports MONGODB_URL
#   python -m pytest Source/arc_mongodb/tests
#
# Uses `mongod` from PATH (or $MONGOD); otherwise downloads the MongoDB Community server for Linux x86_64 into
# $ARC_MONGO_HOME (default ~/.cache/cratis-arc-mongodb). Data lives in $ARC_MONGO_HOME/data. Stop it with
#   Source/arc_mongodb/scripts/start-mongo.sh stop
# Needs Python with pymongo (the package's dependency) to initiate the replica set.
set -euo pipefail

VERSION="${ARC_MONGO_VERSION:-8.0.4}"
PORT="${ARC_MONGO_PORT:-27017}"
HOME_DIR="${ARC_MONGO_HOME:-$HOME/.cache/cratis-arc-mongodb}"
PYTHON="${PYTHON:-python3}"
mkdir -p "$HOME_DIR/data"

if [[ "${1:-}" == "stop" ]]; then
  if [[ -f "$HOME_DIR/mongod.pid" ]]; then kill "$(cat "$HOME_DIR/mongod.pid")" && rm -f "$HOME_DIR/mongod.pid"; fi
  exit 0
fi

MONGOD="${MONGOD:-$(command -v mongod || true)}"
if [[ -z "$MONGOD" ]]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  distro="ubuntu${VERSION_ID//./}"
  archive="mongodb-linux-x86_64-${distro}-${VERSION}"
  if [[ ! -x "$HOME_DIR/$archive/bin/mongod" ]]; then
    echo "Downloading $archive" >&2
    curl -fLsS "https://fastdl.mongodb.org/linux/${archive}.tgz" -o "$HOME_DIR/mongodb.tgz"
    tar -xzf "$HOME_DIR/mongodb.tgz" -C "$HOME_DIR"
    rm -f "$HOME_DIR/mongodb.tgz"
  fi
  MONGOD="$HOME_DIR/$archive/bin/mongod"
fi

if ! "$PYTHON" -c "import socket; socket.create_connection(('127.0.0.1', $PORT), 0.5)" 2>/dev/null; then
  "$MONGOD" --replSet rs0 --bind_ip 127.0.0.1 --port "$PORT" --dbpath "$HOME_DIR/data" \
    --logpath "$HOME_DIR/mongod.log" --pidfilepath "$HOME_DIR/mongod.pid" --fork >&2
fi

"$PYTHON" - "$PORT" >&2 <<'PY'
import sys
import time

from pymongo import MongoClient
from pymongo.errors import OperationFailure

port = int(sys.argv[1])
client = MongoClient(f"mongodb://127.0.0.1:{port}/?directConnection=true", serverSelectionTimeoutMS=10_000)
try:
    client.admin.command("replSetInitiate", {"_id": "rs0", "members": [{"_id": 0, "host": f"127.0.0.1:{port}"}]})
except OperationFailure as error:
    if error.code != 23:  # AlreadyInitialized
        raise
for _ in range(60):
    if client.admin.command("hello").get("isWritablePrimary"):
        break
    time.sleep(0.5)
else:
    sys.exit("The replica set did not elect a primary")
PY

echo "export MONGODB_URL='mongodb://127.0.0.1:${PORT}/?replicaSet=rs0'"
