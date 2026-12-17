# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""ARCCHR0041: find application code that writes a Chronicle-backed read model through its MongoDB collection.

A read model that a Chronicle projection or reducer builds is changed by appending events. A write through the
collection bypasses the events that explain the state and is replaced the next time the model is replayed.

Run it over your source, for example in CI or a pre-commit hook::

    python -m cratis_arc_mongodb.read_model_writes src

The check reads the source without importing it. A class is Chronicle-backed when it is decorated with
``read_model`` from ``cratis_chronicle``, or is the model named by ``@projection(Model)`` or ``@reducer(Model)``
anywhere in the scanned files. A write is a call of a write method on a ``Collection[Model]`` parameter, annotated
variable or attribute, on ``MongoDB.collection(Model)``, or on the driver collection that ``get()`` returns for them.
A line that ends with ``# noqa: ARCCHR0041`` is skipped.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

RULE = "ARCCHR0041"

#: Writes of ``cratis_arc_mongodb.Collection``.
COLLECTION_WRITES = frozenset({"insert", "insert_many", "upsert", "replace", "update", "delete", "delete_many"})

#: Writes of the PyMongo collection that ``Collection.get()`` returns.
DRIVER_WRITES = frozenset(
    {
        "insert_one",
        "insert_many",
        "update_one",
        "update_many",
        "replace_one",
        "delete_one",
        "delete_many",
        "find_one_and_update",
        "find_one_and_replace",
        "find_one_and_delete",
        "bulk_write",
        "drop",
        "rename",
    }
)

_CHRONICLE_PACKAGE = "cratis_chronicle"
_MONGODB_PACKAGE = "cratis_arc_mongodb"
_BACKING = frozenset({"projection", "reducer"})


@dataclass(frozen=True, slots=True)
class Finding:
    """One write to a Chronicle-backed read model."""

    path: Path
    line: int
    column: int
    method: str
    model: str

    def __str__(self) -> str:
        return (
            f"{self.path}:{self.line}:{self.column}: {RULE} '{self.method}' writes to read model '{self.model}', "
            "which only its Chronicle projection or reducer may change. Append an event instead."
        )


class _Imports:
    """The names a module binds from the packages the check recognizes."""

    def __init__(self, tree: ast.Module) -> None:
        self.names: dict[str, tuple[str, str]] = {}
        self.modules: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    self.names[alias.asname or alias.name] = (node.module, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    self.modules[alias.asname or alias.name.split(".")[0]] = alias.name

    def resolves(self, node: ast.expr, package: str, name: str) -> bool:
        """Whether an expression names ``name`` from ``package`` or one of its submodules."""
        if isinstance(node, ast.Name):
            module, original = self.names.get(node.id, ("", ""))
            return original == name and _within(module, package)
        if isinstance(node, ast.Attribute) and node.attr == name and isinstance(node.value, ast.Name):
            return _within(self.modules.get(node.value.id, ""), package)
        return False


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


def _class_name(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.rsplit(".", 1)[-1]
    return None


def _parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return None


def backed_models(trees: Iterable[ast.Module]) -> frozenset[str]:
    """The names of the classes Chronicle builds, from ``read_model`` decorators and projection and reducer targets."""
    backed: set[str] = set()
    for tree in trees:
        imports = _Imports(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for decorator in node.decorator_list:
                call = decorator if isinstance(decorator, ast.Call) else None
                target = call.func if call else decorator
                if imports.resolves(target, _CHRONICLE_PACKAGE, "read_model"):
                    backed.add(node.name)
                elif call and any(imports.resolves(target, _CHRONICLE_PACKAGE, name) for name in _BACKING):
                    keyword = next((k.value for k in call.keywords if k.arg == "read_model"), None)
                    model = _class_name(call.args[0] if call.args else keyword)
                    if model:
                        backed.add(model)
    return frozenset(backed)


def _collection_model(annotation: ast.expr | None, imports: _Imports) -> str | None:
    """The model of a ``Collection[Model]`` annotation."""
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            annotation = ast.parse(annotation.value, mode="eval").body
        except SyntaxError:
            return None
    if isinstance(annotation, ast.Subscript) and imports.resolves(annotation.value, _MONGODB_PACKAGE, "Collection"):
        return _class_name(annotation.slice)
    return None


def _called_collection_model(value: ast.expr | None) -> str | None:
    """The model of ``something.collection(Model, ...)``."""
    value = value.value if isinstance(value, ast.Await) else value
    if (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and value.func.attr == "collection"
        and value.args
    ):
        return _class_name(value.args[0])
    return None


def _scopes(tree: ast.Module) -> Iterator[ast.AST]:
    yield tree
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node


def _own_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes of a scope, without those of the functions nested in it."""
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            stack.extend(ast.iter_child_nodes(node))


def _attribute_models(tree: ast.Module, imports: _Imports) -> dict[str, str]:
    """Collections held by ``self.name`` or a class attribute, by their annotation."""
    models: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and (model := _collection_model(node.annotation, imports)):
            target = node.target
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
                models[target.attr] = model
            elif isinstance(target, ast.Name):
                models.setdefault(target.id, model)
    return models


def _receiver_model(node: ast.expr, local: dict[str, str], attributes: dict[str, str]) -> tuple[str | None, bool]:
    """The model a receiver holds, and whether the receiver is the driver collection from ``get()``."""
    if isinstance(node, ast.Await):
        node = node.value
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and not node.args
    ):
        model, _ = _receiver_model(node.func.value, local, attributes)
        return model, True
    if isinstance(node, ast.Name):
        return local.get(node.id), False
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
        return attributes.get(node.attr), False
    return _called_collection_model(node), False


def check_source(path: Path, tree: ast.Module, backed: frozenset[str], source: str) -> list[Finding]:
    """Find the writes to a backed model in one module."""
    imports = _Imports(tree)
    attributes = _attribute_models(tree, imports)
    lines = source.splitlines()
    findings: list[Finding] = []
    for scope in _scopes(tree):
        local: dict[str, str] = {}
        if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            arguments = scope.args
            for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]:
                if model := _collection_model(argument.annotation, imports):
                    local[argument.arg] = model
        nodes = list(_own_nodes(scope))
        for node in nodes:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if model := _collection_model(node.annotation, imports) or _called_collection_model(node.value):
                    local[node.target.id] = model
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if model := _called_collection_model(node.value):
                    local[node.targets[0].id] = model
        for node in nodes:
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            model, driver = _receiver_model(node.func.value, local, attributes)
            writes = DRIVER_WRITES if driver else COLLECTION_WRITES
            if model not in backed or node.func.attr not in writes:
                continue
            line = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
            if "noqa" in line and RULE in line.split("noqa", 1)[1]:
                continue
            findings.append(Finding(path, node.lineno, node.col_offset + 1, node.func.attr, model or ""))
    return findings


def check_paths(paths: Sequence[Path]) -> list[Finding]:
    """Check the Python files under the paths. Backing is collected across all of them before any write is judged."""
    files: list[Path] = []
    for path in paths:
        files.extend(sorted(path.rglob("*.py")) if path.is_dir() else [path])
    parsed = [(file, tree) for file in files if (tree := _parse(file)) is not None]
    backed = backed_models(tree for _, tree in parsed)
    findings: list[Finding] = []
    for file, tree in parsed:
        findings.extend(check_source(file, tree, backed, file.read_text(encoding="utf-8")))
    return sorted(findings, key=lambda finding: (str(finding.path), finding.line, finding.column))


def main(argv: Sequence[str] | None = None) -> int:
    """Print the findings; exit 1 when there are any, unless ``--warn`` is given."""
    parser = argparse.ArgumentParser(prog="python -m cratis_arc_mongodb.read_model_writes", description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="Files or directories to check")
    parser.add_argument("--warn", action="store_true", help="Report the findings but exit 0")
    arguments = parser.parse_args(argv)
    findings = check_paths(arguments.paths)
    for finding in findings:
        print(finding)
    return 1 if findings and not arguments.warn else 0


if __name__ == "__main__":
    sys.exit(main())
