# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The ``cratis-arc`` command-line tool.

    cratis-arc proxies --app library.app:arc --output frontend/src/api
    cratis-arc build                      # reads [tool.cratis-arc] from pyproject.toml
    cratis-arc routes --app library.app:arc
    cratis-arc serve --app library.app:arc --reload

``--app`` names ``module:attribute``; the attribute is an ``Arc`` or a callable returning one. Without it, the
``app`` key of ``[tool.cratis-arc]`` in the nearest ``pyproject.toml`` is used.
"""

from __future__ import annotations

import argparse
import importlib
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .build import BuildOptions, find_configuration, run_build

if TYPE_CHECKING:
    from .application import Arc

__all__ = ["load_app", "main"]

_APP_VARIABLE = "CRATIS_ARC_APP"


class CliError(Exception):
    """A usage error reported without a traceback."""


def load_app(reference: str) -> Arc:
    """Load ``module:attribute``: an ``Arc`` instance, or a callable returning one."""
    from .application import Arc

    module_name, _, attribute = reference.partition(":")
    if not module_name or not attribute:
        raise CliError(f"'{reference}' must be 'module:attribute', for example 'library.app:arc'")
    if str(Path.cwd()) not in sys.path:
        sys.path.insert(0, str(Path.cwd()))
    module = importlib.import_module(module_name)
    target: Any = module
    for part in attribute.split("."):
        target = getattr(target, part, None)
        if target is None:
            raise CliError(f"'{module_name}' has no attribute '{attribute}'")
    if not isinstance(target, Arc) and callable(target):
        target = target()
    if not isinstance(target, Arc):
        raise CliError(f"'{reference}' is not an Arc application, nor a callable returning one")
    return target


def asgi_from_environment() -> Any:
    """The ASGI application of the ``CRATIS_ARC_APP`` reference (used by ``serve --reload``)."""
    return load_app(os.environ[_APP_VARIABLE]).asgi()


def _settings(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    found = find_configuration()
    root, settings = found if found is not None else (Path.cwd(), {})
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return root, settings


def _app(args: argparse.Namespace, settings: dict[str, Any]) -> str:
    reference = args.app or settings.get("app")
    if not reference:
        raise CliError("Name the application with --app module:attribute, or 'app' in [tool.cratis-arc]")
    return str(reference)


def _options(args: argparse.Namespace, root: Path, settings: dict[str, Any], *, require_output: bool) -> BuildOptions:
    output = args.output or settings.get("proxies")
    if output is None and require_output:
        raise CliError("Name the proxy folder with --output, or 'proxies' in [tool.cratis-arc]")
    proxies = None
    if output is not None:
        proxies = Path(output) if args.output else root / str(output)
    segments = args.segments_to_skip if args.segments_to_skip is not None else settings.get("segments_to_skip")
    beside = args.beside_source or bool(settings.get("beside_source", False))
    return BuildOptions(
        root=root,
        proxies=proxies,
        segments_to_skip=int(segments) if segments is not None else None,
        beside_source=beside,
        remove_stale=not args.keep_stale and bool(settings.get("remove_stale", True)),
        settings=settings,
    )


def _proxies(args: argparse.Namespace) -> int:
    root, settings = _settings(args)
    arc = load_app(_app(args, settings))
    options = _options(args, root, settings, require_output=True)
    from .proxies import generate_proxies

    assert options.proxies is not None
    result = generate_proxies(
        arc,
        options.proxies,
        segments_to_skip=options.segments_to_skip,
        beside_source=options.beside_source,
        remove_stale=options.remove_stale,
        dry_run=args.dry_run,
    )
    verb = "Would write" if args.dry_run else "Wrote"
    for path in result.written:
        print(f"{verb} {path}")
    for path in result.removed:
        print(f"{'Would remove' if args.dry_run else 'Removed'} {path}")
    print(
        f"{len(result.written)} written, {len(result.unchanged)} unchanged, {len(result.removed)} removed "
        f"in {options.proxies}"
    )
    return 0


def _build(args: argparse.Namespace) -> int:
    root, settings = _settings(args)
    arc = load_app(_app(args, settings))
    options = _options(args, root, settings, require_output=False)
    try:
        results = run_build(arc, options, only=args.step or None)
    except KeyError as error:
        raise CliError(str(error.args[0])) from error
    for result in results:
        print(f"{result.name}: {result.message or 'nothing to do'}")
    return 0


def _routes(args: argparse.Namespace) -> int:
    _, settings = _settings(args)
    arc = load_app(_app(args, settings)).build()
    rows: list[tuple[str, str, str]] = []
    for command in arc.commands:
        rows.append(("POST", command.route, command.full_name))
        rows.append(("POST", f"{command.route}/validate", command.full_name))
    for query in arc.queries:
        methods = {"GET": "GET", "QUERY": "QUERY", "both": "GET, QUERY"}[query.options.http_method]
        if not arc.options.query_http_method:
            methods = "GET"
        kind = " (observable)" if query.is_observable else ""
        rows.append((methods, query.route, query.fully_qualified_name + kind))
    width = max((len(r[0]) for r in rows), default=0)
    route_width = max((len(r[1]) for r in rows), default=0)
    for method, route, name in rows:
        print(f"{method:<{width}}  {route:<{route_width}}  {name}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    _, settings = _settings(args)
    reference = _app(args, settings)
    try:
        import uvicorn
    except ImportError as error:
        raise CliError("Serving needs uvicorn: pip install 'cratis-arc[server]'") from error
    if args.reload:
        os.environ[_APP_VARIABLE] = reference
        uvicorn.run(
            "cratis_arc.cli:asgi_from_environment",
            factory=True,
            host=args.host,
            port=args.port,
            reload=True,
            reload_dirs=[str(Path.cwd())],
        )
    else:
        uvicorn.run(load_app(reference).asgi(), host=args.host, port=args.port)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cratis-arc", description="Cratis Arc for Python")
    commands = parser.add_subparsers(dest="command", required=True)

    def with_app(sub: argparse.ArgumentParser) -> argparse.ArgumentParser:
        sub.add_argument("--app", help="the application, as module:attribute (an Arc, or a callable returning one)")
        return sub

    def with_proxy_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--output", help="the folder to generate proxies into")
        sub.add_argument("--segments-to-skip", type=int, help="leading namespace segments left out of folders")
        sub.add_argument("--beside-source", action="store_true", help="place proxies beside the Python source")
        sub.add_argument("--keep-stale", action="store_true", help="do not remove proxies of removed artifacts")

    proxies = with_app(commands.add_parser("proxies", help="generate TypeScript proxies"))
    with_proxy_options(proxies)
    proxies.add_argument("--dry-run", action="store_true", help="report what would change without writing")
    proxies.set_defaults(handler=_proxies)

    build = with_app(commands.add_parser("build", help="generate proxies and the build metadata"))
    with_proxy_options(build)
    build.add_argument("--step", action="append", help="run only this step (repeatable)")
    build.set_defaults(handler=_build)

    routes = with_app(commands.add_parser("routes", help="print the route table"))
    routes.set_defaults(handler=_routes)

    serve = with_app(commands.add_parser("serve", help="run the application with uvicorn"))
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true", help="restart when source files change")
    serve.set_defaults(handler=_serve)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line; returns the exit code."""
    args = _parser().parse_args(argv)
    from .proxies import ProxyGenerationError

    try:
        return int(args.handler(args))
    except (CliError, ProxyGenerationError) as error:
        print(f"cratis-arc: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
