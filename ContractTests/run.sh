#!/usr/bin/env bash
# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# The proxy contract gate. It proves that the TypeScript generated from the fixture application:
#   1. is deterministic (regenerating from scratch produces identical bytes, and a second run changes nothing),
#   2. compiles under strict TypeScript with verbatimModuleSyntax against the published (pinned)
#      @cratis/arc, @cratis/arc.react and @cratis/fundamentals packages.
#
# Requires Python 3.11+ with cratis-arc installed (the repository .venv is used when present), Node.js 22+ and npm.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/.." && pwd)"
python="${PYTHON:-python3}"
if [ -x "$root/.venv/bin/python" ]; then python="$root/.venv/bin/python"; fi
generated="$here/TypeScript/generated"

hash_generated() {
  (cd "$generated" && find . -type f -name '*.ts' -print0 | sort -z | xargs -0 sha256sum | sha256sum)
}

echo "== Generate proxies"
rm -rf "$generated"
"$python" "$here/generate.py"
first="$(hash_generated)"
rm -rf "$generated"
"$python" "$here/generate.py" >/dev/null
second="$(hash_generated)"
if [ "$first" != "$second" ]; then
  echo "Generated proxies changed between consecutive generations." >&2
  exit 1
fi
again="$("$python" "$here/generate.py")"
case "$again" in
  "0 written,"*" 0 removed"*) ;;
  *) echo "Regenerating over existing proxies rewrote files: $again" >&2; exit 1 ;;
esac

echo "== Compile the proxies under strict TypeScript"
cd "$here/TypeScript"
npm ci --no-audit --no-fund --ignore-scripts
npx tsc --noEmit
echo "Contract gate passed."
