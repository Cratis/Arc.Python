# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Shared by the run.sh of every sample. Source it; it sets:
#   samples_root  this folder
#   repo_root     the repository root
#   python        $PYTHON, else the repository .venv, else python3
# and defines die, require_node, npm_ready, wait_for_port, require_docker, check_proxies and check_slices.

samples_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$samples_root/.." && pwd)"

if [ -n "${PYTHON:-}" ]; then
  python="$PYTHON"
elif [ -x "$repo_root/.venv/bin/python" ]; then
  python="$repo_root/.venv/bin/python"
else
  python="python3"
fi

die() {
  echo "$*" >&2
  exit 1
}

require_node() {
  command -v node >/dev/null 2>&1 || die "Node.js 22+ is required for the TypeScript proxies and the web app."
  command -v npm >/dev/null 2>&1 || die "npm is required for the TypeScript proxies and the web app."
}

# Install the npm packages of a sample (from its lockfile) unless they are already there and up to date.
npm_ready() {
  local folder="$1"
  require_node
  if [ ! -d "$folder/node_modules" ] || [ "$folder/package-lock.json" -nt "$folder/node_modules/.package-lock.json" ]; then
    (cd "$folder" && npm ci --no-audit --no-fund)
  fi
}

# wait_for_port <port> <seconds> <what>
wait_for_port() {
  local port="$1" seconds="$2" what="$3"
  for _ in $(seq 1 "$seconds"); do
    if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then return 0; fi
    sleep 1
  done
  die "$what did not answer on port $port within $seconds seconds."
}

require_docker() {
  command -v docker >/dev/null 2>&1 || die "Docker is required to start $1 (or point the sample at your own, see its README)."
  docker info >/dev/null 2>&1 || die "Docker is installed but not running; start it to run $1."
}

# Fail when the committed proxies are not what the Python source generates.
check_proxies() {
  local output
  output="$("$python" -m cratis_arc.cli proxies --dry-run)"
  case "$output" in
    *"0 written,"*" 0 removed"*) echo "Proxies are up to date." ;;
    *) echo "$output" >&2; die "The committed proxies are stale: run ./run.sh proxies and commit the result." ;;
  esac
}

check_slices() {
  "$python" "$samples_root/check_slices.py" "$1"
}
