# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Serves the fixture application for the runtime contract. Prints ARC_READY once listening."""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402

from contract_app.app import arc  # noqa: E402


async def ready() -> None:
    print("ARC_READY", flush=True)


arc.on_startup(ready)
uvicorn.run(arc.asgi(), host="127.0.0.1", port=int(os.environ.get("PORT", "4748")), log_level="warning")
