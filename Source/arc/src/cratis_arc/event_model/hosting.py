# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Serves the ``/.cratis/event-model`` explorer and its API: the same routes as the C# and Elixir explorers.

| Route | Answers |
| --- | --- |
| ``/.cratis/event-model/`` | the explorer |
| ``/.cratis/event-model/hierarchy`` | the projects and their documents |
| ``/.cratis/event-model/documents/{project}/{document}/model`` | the board model |
| ``/.cratis/event-model/documents/{project}/{document}/source`` | the Screenplay source |
| ``/.cratis/event-model/assets/*`` | the explorer's files |

The model is read from what the build embedded; in Development, when nothing was built, it is computed when asked.
"""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, RedirectResponse, Response

from ..hosting.routes import HttpRoute
from .store import MODEL_SUFFIX, SOURCE_SUFFIX, GeneratedModel, event_model_directory, generate, read_embedded

if TYPE_CHECKING:
    from ..application import Arc
    from ..hosting.asgi import ArcHost

__all__ = ["EXPLORER_DIRECTORY", "PREFIX", "enabled", "install", "model_of"]

PREFIX = "/.cratis/event-model"
EXPLORER_DIRECTORY = Path(__file__).parent / "explorer"
_INSTALLED = "event_model.installed"
_NOT_BUILT = (
    "The event model explorer is not built into this package. Run `npm ci && npm run build` in "
    "Source/event_model_viewer."
)
_CONTENT_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".html": "text/html",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".wasm": "application/wasm",
}


def install(arc: Arc) -> None:
    """Add the explorer route to ``arc``. Whether it answers is decided per request (:func:`enabled`)."""
    if arc.features.get(_INSTALLED):
        return
    arc.features[_INSTALLED] = True
    arc.add_route(HttpRoute(path=PREFIX, methods=("GET",), handler=_handle, prefix=True))


def enabled(arc: Arc) -> bool:
    """``ArcOptions.event_model``, or Development only when unset; never with introspection switched off."""
    if arc.options.introspection_mode is False:
        return False
    if arc.options.event_model is None:
        return arc.options.is_development
    return arc.options.event_model


def model_of(arc: Arc) -> GeneratedModel | None:
    """The embedded event model of ``arc``; in Development, when nothing was built, the model computed now."""
    directory = event_model_directory(arc)
    embedded = read_embedded(directory) if directory is not None else None
    if embedded is not None:
        return embedded
    return generate(arc) if arc.options.is_development else None


async def _handle(request: Request, host: ArcHost) -> Response | None:
    arc = host.arc
    if not enabled(arc):
        return None
    context = await host.context_or_401(request)
    if isinstance(context, Response):
        return context
    denied = host.discovery_allowed(context)
    if denied is not None:
        return denied
    response = _route(arc, request, request.url.path[len(PREFIX) :])
    response.headers["Cache-Control"] = "no-store"
    return response


def _route(arc: Arc, request: Request, rest: str) -> Response:
    # The explorer's assets are relative to the document, so it is served from a path with a slash.
    if rest == "":
        return RedirectResponse(request.url.path + "/", status_code=301)
    if rest == "/":
        return _asset("index.html")
    if rest == "/hierarchy":
        model = model_of(arc)
        return _json([model.hierarchy()] if model is not None else [])
    if rest.startswith("/documents/"):
        return _document(arc, rest[len("/documents/") :])
    if rest.startswith("/assets/"):
        return _asset(rest[1:])
    return _not_found()


def _document(arc: Arc, rest: str) -> Response:
    parts = rest.split("/")
    if len(parts) != 3 or parts[2] not in ("model", "source"):
        return _not_found()
    project, document, part = unquote(parts[0]), unquote(parts[1]), parts[2]
    model = model_of(arc)
    if model is None or model.project_id != project:
        return _not_found()
    content = model.document(document, MODEL_SUFFIX if part == "model" else SOURCE_SUFFIX)
    if content is None:
        return _not_found()
    if part == "model":
        return Response(content, media_type="application/json")
    return PlainTextResponse(content)


def _asset(relative: str) -> Response:
    """Only files inside the packaged explorer can be read; nothing a request states reaches anywhere else."""
    root = EXPLORER_DIRECTORY.resolve()
    decoded = unquote(relative)
    if ".." in decoded.split("/") or "\\" in decoded or "\x00" in decoded:
        return _not_found()
    path = (root / decoded).resolve()
    if not path.is_relative_to(root) or path == root:
        return _not_found()
    if path.is_file():
        content_type = _CONTENT_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
        return FileResponse(path, media_type=content_type or "application/octet-stream")
    if relative == "index.html":
        return PlainTextResponse(_NOT_BUILT, status_code=404)
    return _not_found()


def _json(body: Any) -> Response:
    return Response(json.dumps(body), media_type="application/json")


def _not_found() -> Response:
    return PlainTextResponse("Not found.", status_code=404)
