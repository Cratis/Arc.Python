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
variable or attribute of the same class (also ``Collection[Model] | None``), on ``MongoDB.collection(Model)``, on
``through(overlay)`` of one of them, or on the driver collection that ``get()`` returns for them, inline or bound to a
name. A name follows its latest binding in the source. A call with ``# noqa: ARCCHR0041`` on any of its lines is
skipped.

A path that does not exist exits with 2. A file that cannot be read or parsed is reported and fails the check unless
``--warn`` is given.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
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


@dataclass(frozen=True, slots=True)
class Unchecked:
    """A file the check could not read or parse, so its writes are unknown."""

    path: Path
    reason: str

    def __str__(self) -> str:
        return f"{self.path}: {RULE} could not check this file ({self.reason})"


@dataclass(slots=True)
class Report:
    """What a run found: the writes, and the files it could not check."""

    findings: list[Finding] = field(default_factory=list)
    unchecked: list[Unchecked] = field(default_factory=list)


def _parse(path: Path) -> tuple[str, ast.Module] | Unchecked:
    try:
        source = path.read_text(encoding="utf-8")
        return source, ast.parse(source, filename=str(path))
    except SyntaxError as error:
        return Unchecked(path, f"syntax error on line {error.lineno}")
    except UnicodeDecodeError:
        return Unchecked(path, "not UTF-8")
    except (OSError, ValueError, RecursionError, MemoryError) as error:
        return Unchecked(path, type(error).__name__)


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
    """The model of a ``Collection[Model]`` annotation, also optional (``| None``, ``Optional[...]``)."""
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            annotation = ast.parse(annotation.value, mode="eval").body
        except SyntaxError:
            return None
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return _collection_model(annotation.left, imports) or _collection_model(annotation.right, imports)
    if not isinstance(annotation, ast.Subscript):
        return None
    if imports.resolves(annotation.value, _MONGODB_PACKAGE, "Collection"):
        return _class_name(annotation.slice)
    if _class_name(annotation.value) in {"Optional", "Union"}:
        members = annotation.slice.elts if isinstance(annotation.slice, ast.Tuple) else [annotation.slice]
        return next((model for member in members if (model := _collection_model(member, imports))), None)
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


def _scopes(tree: ast.Module, imports: _Imports) -> Iterator[tuple[ast.AST, dict[str, str]]]:
    """Every scope with the collection attributes of the class it is in: the module, then each function."""
    yield tree, {}
    yield from _function_scopes(tree, {}, imports)


def _function_scopes(
    node: ast.AST, attributes: dict[str, str], imports: _Imports
) -> Iterator[tuple[ast.AST, dict[str, str]]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ClassDef):
            yield from _function_scopes(child, _attribute_models(child, imports), imports)
        elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            yield child, attributes
            yield from _function_scopes(child, attributes, imports)
        else:
            yield from _function_scopes(child, attributes, imports)


def _own_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes of a scope, without those of the functions nested in it."""
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            stack.extend(ast.iter_child_nodes(node))


def _attribute_models(cls: ast.ClassDef, imports: _Imports) -> dict[str, str]:
    """Collections a class holds, by annotation: class-level attributes and ``self.name`` in its own methods."""
    models: dict[str, str] = {}
    for statement in cls.body:
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            if model := _collection_model(statement.annotation, imports):
                models[statement.target.id] = model
        elif isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            for node in _own_nodes(statement):
                if not isinstance(node, ast.AnnAssign):
                    continue
                target = node.target
                if (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                    and (model := _collection_model(node.annotation, imports))
                ):
                    models[target.attr] = model
    return models


#: What a name holds: the model of the collection, and whether it is the driver collection from ``get()``.
_Held = tuple[str, bool]


def _receiver_model(node: ast.expr, local: dict[str, _Held], attributes: dict[str, str]) -> tuple[str | None, bool]:
    """The model a receiver holds, and whether the receiver is the driver collection from ``get()``."""
    if isinstance(node, ast.Await):
        node = node.value
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and not node.args
        and node.func.attr == "get"
    ):
        model, driver = _receiver_model(node.func.value, local, attributes)
        return (model, True) if not driver else (None, False)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "through":
        model, driver = _receiver_model(node.func.value, local, attributes)
        return (model, False) if not driver else (None, False)
    if isinstance(node, ast.Name):
        return local.get(node.id, (None, False))
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
        return attributes.get(node.attr), False
    return _called_collection_model(node), False


def _suppressed(lines: list[str], node: ast.expr) -> bool:
    """Whether any line of the call carries ``noqa: ARCCHR0041``, where a formatter may have moved it."""
    for number in range(node.lineno, (node.end_lineno or node.lineno) + 1):
        line = lines[number - 1] if number <= len(lines) else ""
        if "noqa" in line and RULE in line.split("noqa", 1)[1]:
            return True
    return False


def _binding(node: ast.AST) -> tuple[str, ast.expr | None, ast.expr | None] | None:
    """The name a statement binds, with its annotation and value."""
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id, node.annotation, node.value
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id, None, node.value
    return None


def check_source(path: Path, tree: ast.Module, backed: frozenset[str], source: str) -> list[Finding]:
    """Find the writes to a backed model in one module."""
    imports = _Imports(tree)
    lines = source.splitlines()
    findings: list[Finding] = []
    for scope, attributes in _scopes(tree, imports):
        local: dict[str, _Held] = {}
        if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            arguments = scope.args
            for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]:
                if model := _collection_model(argument.annotation, imports):
                    local[argument.arg] = (model, False)
        # A binding takes effect where its statement ends, so a call inside its value still sees the earlier one.
        events: list[tuple[tuple[int, int], int, ast.AST]] = []
        for node in _own_nodes(scope):
            if _binding(node) is not None:
                events.append(((node.end_lineno or node.lineno, node.end_col_offset or 0), 1, node))  # type: ignore[attr-defined]
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                events.append(((node.lineno, node.col_offset), 0, node))
        for _, _, node in sorted(events, key=lambda event: (event[0], event[1])):
            if (binding := _binding(node)) is not None:
                name, annotation, value = binding
                if model := _collection_model(annotation, imports):
                    local[name] = (model, False)
                elif value is not None and (held := _receiver_model(value, local, attributes))[0]:
                    local[name] = (held[0] or "", held[1])
                else:
                    local.pop(name, None)
                continue
            assert isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            model, driver = _receiver_model(node.func.value, local, attributes)
            writes = DRIVER_WRITES if driver else COLLECTION_WRITES
            if model not in backed or node.func.attr not in writes or _suppressed(lines, node):
                continue
            findings.append(Finding(path, node.lineno, node.col_offset + 1, node.func.attr, model or ""))
    return findings


def check(paths: Sequence[Path]) -> Report:
    """Check the Python files under the paths. Backing is collected across all of them before any write is judged."""
    files: list[Path] = []
    for path in paths:
        files.extend(sorted(path.rglob("*.py")) if path.is_dir() else [path])
    report = Report()
    parsed: list[tuple[Path, str, ast.Module]] = []
    for file in files:
        result = _parse(file)
        if isinstance(result, Unchecked):
            report.unchecked.append(result)
        else:
            parsed.append((file, *result))
    backed = backed_models(tree for _, _, tree in parsed)
    for file, source, tree in parsed:
        try:
            report.findings.extend(check_source(file, tree, backed, source))
        except RecursionError:
            report.unchecked.append(Unchecked(file, "RecursionError"))
    report.findings.sort(key=lambda finding: (str(finding.path), finding.line, finding.column))
    return report


def check_paths(paths: Sequence[Path]) -> list[Finding]:
    """The writes found under the paths. Use :func:`check` to also learn which files could not be checked."""
    return check(paths).findings


def main(argv: Sequence[str] | None = None) -> int:
    """Print the findings; exit 1 when there are any or a file could not be checked, unless ``--warn`` is given.

    A path that does not exist exits with 2, with or without ``--warn``.
    """
    parser = argparse.ArgumentParser(prog="python -m cratis_arc_mongodb.read_model_writes", description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="Files or directories to check")
    parser.add_argument("--warn", action="store_true", help="Report the findings but exit 0")
    arguments = parser.parse_args(argv)
    missing = [path for path in arguments.paths if not path.exists()]
    if missing:
        for path in missing:
            print(f"{path}: {RULE} no such file or directory", file=sys.stderr)
        return 2
    report = check(arguments.paths)
    for unchecked in report.unchecked:
        print(unchecked, file=sys.stderr)
    for finding in report.findings:
        print(finding)
    return 1 if (report.findings or report.unchecked) and not arguments.warn else 0


if __name__ == "__main__":
    sys.exit(main())
