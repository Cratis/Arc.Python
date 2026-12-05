#!/usr/bin/env bash
# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Tests every sample against the Arc source in this repository: the vertical-slice layout, the committed proxies,
# the specifications and the web build (npm ci and npm run build, from each sample's lockfile).
#
#   Tasks     the smallest Arc application: no database, no Docker
#   Library   Chronicle: commands run on in-memory fakes; the query specifications need MONGODB_URL and the kernel
#             specification CHRONICLE_CONNECTION_STRING, and are skipped without them
#   Showcase  the showcase pages: the MongoDB specifications need MONGODB_URL and are skipped without it
#
# Python is $PYTHON, else the repository .venv, else python3, with cratis-arc[server], cratis-arc-mongodb,
# cratis-arc-chronicle, pytest, pytest-asyncio and httpx installed. Node.js 22+ and npm build the web apps.
set -euo pipefail

samples="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

for sample in Tasks Library Showcase; do
  echo "== $sample"
  "$samples/$sample/run.sh" test
done
