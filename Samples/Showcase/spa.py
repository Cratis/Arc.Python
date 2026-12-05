# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Serves the built web app from the Arc host, so one port serves both (``./run.sh`` builds it first)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cratis_arc import Arc
from cratis_arc.hosting.routes import HttpRoute
from starlette.requests import Request
from starlette.responses import FileResponse, Response

RESERVED = ("/api/", "/.cratis/")


def serve_web_app(arc: Arc, folder: Path) -> None:
    """Answer GET requests outside ``/api`` and ``/.cratis`` from ``folder``, falling back to its index.html."""
    root = folder.resolve()

    async def handler(request: Request, host: Any) -> Response | None:
        path = request.url.path
        if any(path.startswith(prefix) or path == prefix.rstrip("/") for prefix in RESERVED):
            return None
        index = root / "index.html"
        if not index.is_file():
            return None
        target = (root / path.lstrip("/")).resolve()
        if root in target.parents and target.is_file():
            return FileResponse(target)
        return FileResponse(index)

    arc.add_route(HttpRoute("/", ("GET", "HEAD"), handler, prefix=True))
