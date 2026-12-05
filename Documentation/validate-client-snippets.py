#!/usr/bin/env python3
# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Check every shared-docs Python snippet, and run it against this repository's packages.

`Documentation/client-snippets/**` is not a documentation page. It is the Python side of the backend language
tabs the shared Arc pages render through `<ArcBackendTabs snippet="..." />`, beside the C# snippets in Arc. Nothing
else compiles a Markdown file, so without this gate a renamed decorator or an invented API keeps rendering on the
published site.

Static checks (standard library only, always run):

* The snippet contract: every file holds exactly one fence, ```python, and nothing else.
* Coverage: the snippet ids equal the C# ids in Arc's `Documentation/client-snippets`. Arc is found through the
  `ARC_REPOSITORY` environment variable (CI checks Arc out there), else the sibling checkout `../Arc`. Without
  either the coverage check is reported as not run.
* Syntax: each snippet compiles with `compile()`.
* Names: every global name a snippet reads is imported, defined or a builtin (annotations under
  `from __future__ import annotations` are left to the execution check).

Execution check (needs `cratis-arc`, `cratis-arc-mongodb` and `cratis-arc-chronicle`): each snippet is imported as
a module in its own interpreter, next to a small fixture application (`library`, `myapp`) that supplies the domain
types snippets import. Several fixture modules are other snippets, so a test snippet runs against the snippet it
tests. Then, for a snippet that declares commands or read models, an `Arc` application is built over it and its
TypeScript proxies are rendered, and every `test_*` function it defines is run. A snippet that imports a
third-party package that is not installed (for example SQLAlchemy) is reported as not executed; one that imports
a missing Cratis or Pydantic name is a defect. The packages are taken from the interpreter running this script,
else from the repository's `.venv`. When neither has them the execution check is reported as not run, or, with
`--strict` or `CI` set, the run is blocked.

Usage:
    python3 Documentation/validate-client-snippets.py [--strict] [--python PATH]
    python3 Documentation/validate-client-snippets.py --self-test

Exit codes:
    0  every snippet satisfied the checks that ran
    1  a snippet violated a check (or no snippets were found)
    2  the check could not run; the output carries the BLOCKED marker
"""

from __future__ import annotations

import argparse
import builtins
import concurrent.futures
import json
import os
import re
import subprocess
import symtable
import sys
import tempfile
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

EXIT_CLEAN, EXIT_DEFECTS, EXIT_BLOCKED = 0, 1, 2
BLOCKED_MARKER = "BLOCKED: could not validate the Python snippets"

DOCUMENTATION = Path(__file__).resolve().parent
REPOSITORY = DOCUMENTATION.parent
SNIPPETS = DOCUMENTATION / "client-snippets"

FENCE = re.compile(r"\A```python\n(?P<body>(?:(?!^```).*\n)*?)```\n?\Z", re.MULTILINE)
REQUIRED_PACKAGES = ("cratis_arc", "cratis_arc_mongodb", "cratis_arc_chronicle", "cratis_chronicle", "pydantic")
# Imports that must resolve: a missing module or name under these is an invented API, never a missing extra.
FRAMEWORK_MODULES = (*REQUIRED_PACKAGES, "starlette", "pymongo")
SNIPPET_PACKAGE = "docs_snippet"
EXECUTION_TIMEOUT = 120


class Blocked(Exception):
    """The check cannot run here."""


@dataclass
class Snippet:
    id: str
    path: Path
    body: str = ""


@dataclass
class Report:
    examined: int = 0
    defects: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    executed: int = 0
    tests_run: int = 0
    not_executed: list[str] = field(default_factory=list)


# ─── Fixture application ──────────────────────────────────────────────────────
# Module path -> source, or ("snippet", id) to use that snippet's code as the module.

_CONCEPT_IMPORTS = """\
from __future__ import annotations

import enum
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

from cratis_arc import command, concept, read_model
from pydantic import BaseModel, Field
"""


def _id_concept(name: str) -> str:
    return f"""

@concept
@dataclass(frozen=True)
class {name}:
    value: UUID

    @staticmethod
    def new() -> {name}:
        return {name}(uuid4())
"""


def _text_concept(name: str) -> str:
    return f"""

@concept
@dataclass(frozen=True)
class {name}:
    value: str
"""


FIXTURES: dict[str, str | tuple[str, str]] = {
    "library/__init__.py": "",
    "library/authors/concepts.py": ("snippet", "scenarios/vertical-slices/state-change/concepts"),
    "library/authors/__init__.py": """\
from cratis_arc import read_model
from pydantic import BaseModel

from library.authors.concepts import AuthorId, AuthorName

__all__ = ["Author", "AuthorId", "AuthorName"]


@read_model
class Author(BaseModel):
    id: AuthorId
    name: AuthorName
""",
    "library/authors/registration.py": ("snippet", "scenarios/vertical-slices/state-change/registration"),
    "library/authors/recording.py": ("snippet", "scenarios/test-a-command/command-under-test"),
    "library/authors/renaming.py": ("snippet", "scenarios/use-current-state-in-a-command/rename-author"),
    "library/authors/listing.py": ("snippet", "scenarios/vertical-slices/state-view/author-list"),
    "library/authors/author_id.py": ("snippet", "capstone/author-id"),
    "library/authors/register_author.py": ("snippet", "capstone/register-author"),
    "library/authors/registering.py": """\
from cratis_arc import command
from pydantic import BaseModel

from library.authors import AuthorId, AuthorName


@command
class RegisterAuthor(BaseModel):
    id: AuthorId
    name: AuthorName

    def handle(self) -> None:
        return None
""",
    "library/authoring.py": ("snippet", "testing-with-cratis/register-author"),
    "library/books/concepts.py": ("snippet", "tutorial/books-and-relationships/book-concepts"),
    "library/books/__init__.py": """\
from cratis_arc import read_model
from pydantic import BaseModel

from library.authors import AuthorId
from library.books.concepts import BookId, BookTitle

__all__ = ["Book", "BookId", "BookTitle"]


@read_model
class Book(BaseModel):
    id: BookId
    author_id: AuthorId
    title: BookTitle
""",
    "library/catalog.py": ("snippet", "site-concepts/event-modeling/reserve-book"),
    "library/cqrs.py": ("snippet", "site-concepts/cqrs/author-read-model"),
    "library/lending.py": ("snippet", "site-concepts/event-driven-architecture/loan-confirmation-reactor"),
    "library/members/__init__.py": ("snippet", "scenarios/vertical-slices/translator/member-concepts"),
    "library/members/registration.py": ("snippet", "scenarios/vertical-slices/translator/member-registration"),
    "library/reservations/__init__.py": ("snippet", "scenarios/vertical-slices/automation/reservation-domain"),
    "library/roles.py": """\
from enum import StrEnum


class LibraryRole(StrEnum):
    LIBRARIAN = "Librarian"
""",
    "library/identity.py": """\
from __future__ import annotations

from typing import ClassVar

from pydantic import BaseModel

from library.members import MemberId
from library.roles import LibraryRole


class Member(BaseModel):
    id: MemberId
    subject: str
    role: LibraryRole
    name: str


class LibraryIdentity(BaseModel):
    NONE: ClassVar[LibraryIdentity]

    id: MemberId | None = None
    role: LibraryRole | None = None
    name: str = ""


LibraryIdentity.NONE = LibraryIdentity()
""",
    # SQLAlchemy is optional: importing the whole `library` package (as a host does) must not need it.
    "library/db.py": """\
import importlib.util

if importlib.util.find_spec("sqlalchemy") is not None:
    from library._db import AuthorRow, BookRow, LibraryBase  # noqa: F401
""",
    "library/_db.py": """\
from uuid import UUID

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class LibraryBase(DeclarativeBase):
    pass


class AuthorRow(LibraryBase):
    __tablename__ = "authors"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)


class BookRow(LibraryBase):
    __tablename__ = "books"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    author_id: Mapped[UUID]
    title: Mapped[str]
""",
    "myapp/__init__.py": "",
    "myapp/accounts.py": _CONCEPT_IMPORTS
    + _id_concept("AccountId")
    + _id_concept("CustomerId")
    + _text_concept("AccountHolder")
    + _text_concept("AccountName")
    + """

@read_model
class Account(BaseModel):
    id: AccountId
    owner: AccountHolder
""",
    "myapp/carts.py": _CONCEPT_IMPORTS + _id_concept("CartId"),
    "myapp/customers.py": _CONCEPT_IMPORTS
    + _id_concept("CustomerId")
    + """

from cratis_chronicle import read_model as chronicle_read_model


@chronicle_read_model
class Customer(BaseModel):
    name: str = ""


@command
class RegisterCustomer(BaseModel):
    customer_id: CustomerId = Field(json_schema_extra={"key": True})
    name: str

    def handle(self) -> None:
        return None
""",
    "myapp/lending/__init__.py": _CONCEPT_IMPORTS
    + _id_concept("LoanId")
    + _id_concept("ApplicantId")
    + """

@dataclass(frozen=True)
class CreditScore:
    value: int


class RiskBand(enum.Enum):
    LOW = "low"
    HIGH = "high"


@dataclass(frozen=True)
class LoanAssessment:
    loan_id: LoanId
    credit_score: CreditScore
    band: RiskBand | None = None


class CreditBureau(Protocol):
    def get_score(self, applicant: ApplicantId) -> CreditScore: ...

    async def fetch_score(self, applicant: ApplicantId) -> CreditScore: ...


class RiskModel(Protocol):
    def band(self, applicant: ApplicantId) -> RiskBand: ...
""",
    "myapp/lending/assess_loan.py": ("snippet", "scenarios/provide-data-to-a-command/assess-loan"),
    "myapp/ledgers/__init__.py": _CONCEPT_IMPORTS
    + _id_concept("LedgerId")
    + _id_concept("AccountId")
    + """

from cratis_chronicle import event_type
from cratis_chronicle import read_model as chronicle_read_model


@chronicle_read_model
class LedgerBalance(BaseModel):
    balance: Decimal = Decimal(0)


@chronicle_read_model
class AccountBalance(BaseModel):
    balance: Decimal = Decimal(0)


@event_type
@dataclass
class LedgerSettled:
    balance: Decimal


@event_type
@dataclass
class FundsWithdrawn:
    amount: Decimal
    balance: Decimal
""",
    "myapp/ledgers/commands.py": ("snippet", "scenarios/use-current-state-in-a-command/chronicle-commands"),
    "myapp/orders.py": _CONCEPT_IMPORTS
    + _id_concept("OrderId")
    + """

from cratis_chronicle import read_model as chronicle_read_model


class OrderStatus(enum.Enum):
    DRAFT = "draft"
    READY_FOR_SUBMISSION = "ready-for-submission"


@chronicle_read_model
class OrderReadModel(BaseModel):
    status: OrderStatus = OrderStatus.DRAFT
    destination: str = ""
    total_weight: Decimal = Decimal(0)


@command
class SubmitOrder(BaseModel):
    order_id: OrderId = Field(json_schema_extra={"key": True})

    def handle(self) -> None:
        return None


@dataclass(frozen=True)
class ShippingQuote:
    price: Decimal


ShippingQuote.NONE = ShippingQuote(Decimal(0))  # type: ignore[attr-defined]


class ShippingRates(Protocol):
    async def quote(self, destination: str, weight: Decimal) -> ShippingQuote: ...
""",
    "myapp/profiles.py": ("snippet", "frontend/react/command-form/validation/profile-command"),
}


# ─── Static checks ────────────────────────────────────────────────────────────


def relative(path: Path) -> str:
    try:
        return str(path.relative_to(REPOSITORY))
    except ValueError:
        return str(path)


def discover(root: Path) -> list[Snippet]:
    return [
        Snippet(path.relative_to(root).with_suffix("").as_posix(), path)
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix in (".md", ".mdx")
    ]


def check_contract(snippet: Snippet, report: Report) -> bool:
    text = snippet.path.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = FENCE.match(text)
    if match is None:
        fences = len(re.findall(r"^```", text, re.MULTILINE))
        report.defects.append(
            f"{relative(snippet.path)}: must hold exactly one ```python fence and nothing else "
            f"(found {fences // 2 if fences % 2 == 0 else fences} fence(s)"
            f"{', first line ' + repr(text.splitlines()[0]) if text else ', empty file'})"
        )
        return False
    snippet.body = match.group("body")
    if not snippet.body.strip():
        report.defects.append(f"{relative(snippet.path)}: the python fence is empty")
        return False
    return True


def arc_snippets_root() -> Path | None:
    configured = os.environ.get("ARC_REPOSITORY")
    if configured:
        root = Path(configured) / "Documentation" / "client-snippets"
        if not root.is_dir():
            raise Blocked(f"ARC_REPOSITORY is set but has no Documentation/client-snippets: {configured}")
        return root
    sibling = REPOSITORY.parent / "Arc" / "Documentation" / "client-snippets"
    return sibling if sibling.is_dir() else None


def check_coverage(ids: set[str], arc_root: Path | None, report: Report) -> None:
    if arc_root is None:
        report.notes.append("Coverage against Arc's C# snippets not checked: set ARC_REPOSITORY or check out ../Arc")
        return
    expected = {s.id for s in discover(arc_root)}
    for missing in sorted(expected - ids):
        report.defects.append(f"{missing}: Arc has a C# snippet with this id but there is no Python snippet")
    for extra in sorted(ids - expected):
        report.defects.append(f"{extra}: no C# snippet in Arc has this id, so no page shows it")
    report.notes.append(f"Coverage: {len(ids & expected)} of {len(expected)} C# snippet ids in {arc_root}")


def undefined_names(code: str, filename: str) -> list[str]:
    """Global names the code reads that nothing binds: not imported, not defined, not a builtin."""
    module = symtable.symtable(code, filename, "exec")
    bound = {s.get_name() for s in module.get_symbols() if s.is_assigned() or s.is_imported()}
    read: set[str] = set()

    def walk(table: symtable.SymbolTable) -> None:
        for symbol in table.get_symbols():
            name = symbol.get_name()
            if table is module:
                if symbol.is_referenced():
                    read.add(name)
            elif symbol.is_referenced() and (symbol.is_global() and not symbol.is_declared_global()):
                read.add(name)
            elif symbol.is_declared_global() and symbol.is_assigned():
                bound.add(name)
        for child in table.get_children():
            walk(child)

    walk(module)
    return sorted(read - bound - set(dir(builtins)) - {"__name__", "__file__", "__doc__"})


def check_code(snippet: Snippet, report: Report) -> bool:
    try:
        compile(snippet.body, snippet.id, "exec", dont_inherit=True)
    except SyntaxError as error:
        report.defects.append(f"{relative(snippet.path)}:{(error.lineno or 0) + 1}: syntax error: {error.msg}")
        return False
    missing = undefined_names(snippet.body, snippet.id)
    if missing:
        report.defects.append(f"{relative(snippet.path)}: reads names nothing defines or imports: {', '.join(missing)}")
        return False
    return True


# ─── Execution check ──────────────────────────────────────────────────────────

WORKER = r"""
import asyncio, importlib, inspect, json, sys, traceback

FRAMEWORK = tuple(sys.argv[3].split(","))
module_name, package = sys.argv[1], sys.argv[2]
sys.path.insert(0, sys.argv[4])
outcome = {"status": "ok", "tests": 0, "message": ""}


def finish(status, message=""):
    outcome["status"], outcome["message"] = status, message
    print("@@RESULT@@" + json.dumps(outcome))
    sys.exit(0)


import cratis_arc_chronicle  # noqa: F401  (registers events as appended values, as an application would)

try:
    module = importlib.import_module(module_name)
except ModuleNotFoundError as error:
    root = (error.name or "").split(".")[0]
    if root and root not in FRAMEWORK and root not in ("library", "myapp", package):
        finish("skipped", f"needs the '{root}' package, which is not installed")
    finish("failed", "import failed:\n" + traceback.format_exc(limit=-3))
except Exception:
    finish("failed", "import failed:\n" + traceback.format_exc(limit=-3))

from cratis_arc import Arc
from cratis_arc.proxies import render_proxies

declared = [
    value for value in vars(module).values()
    if getattr(value, "__module__", None) == module_name
    and any(hasattr(value, a) for a in ("__arc_command__", "__arc_read_model__"))
]
if declared:
    try:
        arc = Arc("Snippet", packages=[module_name]).build()
        if not arc.commands and not arc.queries and not arc.read_models:
            finish("failed", "Arc found none of the commands or read models the snippet declares")
        render_proxies(arc)
    except Exception:
        finish("failed", "building the application or its proxies failed:\n" + traceback.format_exc(limit=-3))

for name, value in list(vars(module).items()):
    if not name.startswith("test_") or not inspect.isfunction(value) or value.__module__ != module_name:
        continue
    try:
        result = value()
        if inspect.isawaitable(result):
            asyncio.run(result)
        outcome["tests"] += 1
    except Exception:
        finish("failed", f"{name} failed:\n" + traceback.format_exc(limit=-3))
finish("ok")
"""


def has_packages(python: str) -> bool:
    probe = "import " + ", ".join(REQUIRED_PACKAGES)
    try:
        completed = subprocess.run([python, "-c", probe], capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def find_interpreter(explicit: str | None) -> str | None:
    if explicit:
        if not has_packages(explicit):
            raise Blocked(f"{explicit} cannot import {', '.join(REQUIRED_PACKAGES)}")
        return explicit
    candidates = [sys.executable]
    for venv in (REPOSITORY / ".venv" / "bin" / "python", REPOSITORY / ".venv" / "Scripts" / "python.exe"):
        if venv.exists():
            candidates.append(str(venv))
    return next((c for c in candidates if has_packages(c)), None)


def module_slug(snippet_id: str) -> str:
    return re.sub(r"\W", "_", snippet_id.replace("/", "__")).lower()


def write_fixtures(folder: Path, bodies: dict[str, str]) -> None:
    for relative_path, source in FIXTURES.items():
        target = folder / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(source, tuple):
            text = bodies.get(source[1])
            if text is None:
                raise Blocked(f"fixture {relative_path} needs snippet {source[1]}, which is missing or invalid")
        else:
            text = source
        target.write_text(text, encoding="utf-8")
    for package in {p.parent for p in folder.rglob("*.py")}:
        (package / "__init__.py").touch()


def execute(snippets: list[Snippet], python: str, report: Report) -> None:
    bodies = {s.id: s.body for s in snippets}
    with tempfile.TemporaryDirectory(prefix="arc-python-snippets-") as temporary:
        folder = Path(temporary)
        write_fixtures(folder, bodies)
        package = folder / SNIPPET_PACKAGE
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        worker = folder / "_worker.py"
        worker.write_text(WORKER, encoding="utf-8")
        for snippet in snippets:
            (package / f"{module_slug(snippet.id)}.py").write_text(snippet.body, encoding="utf-8")

        environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "CRATIS_ENVIRONMENT": "Production"}
        environment.pop("MONGODB_URL", None)

        def run(snippet: Snippet) -> tuple[Snippet, dict[str, object]]:
            module = f"{SNIPPET_PACKAGE}.{module_slug(snippet.id)}"
            arguments = [python, "-I", str(worker), module, SNIPPET_PACKAGE, ",".join(FRAMEWORK_MODULES), str(folder)]
            try:
                completed = subprocess.run(
                    arguments,
                    capture_output=True,
                    text=True,
                    timeout=EXECUTION_TIMEOUT,
                    cwd=folder,
                    env=environment,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return snippet, {"status": "failed", "message": f"did not finish in {EXECUTION_TIMEOUT} seconds"}
            for line in completed.stdout.splitlines():
                if line.startswith("@@RESULT@@"):
                    return snippet, json.loads(line[len("@@RESULT@@") :])
            output = (completed.stdout + completed.stderr).strip()
            return snippet, {"status": "failed", "message": f"the interpreter exited {completed.returncode}:\n{output}"}

        workers = max(1, min(8, os.cpu_count() or 1))
        with concurrent.futures.ThreadPoolExecutor(workers) as pool:
            for snippet, outcome in sorted(pool.map(run, snippets), key=lambda pair: pair[0].id):
                status, message = outcome.get("status"), str(outcome.get("message", ""))
                if status == "ok":
                    report.executed += 1
                    report.tests_run += int(outcome.get("tests", 0))  # type: ignore[call-overload]
                elif status == "skipped":
                    report.not_executed.append(f"{snippet.id}: {message}")
                else:
                    report.defects.append(f"{relative(snippet.path)}: {textwrap.indent(message, '    ').strip()}")


# ─── Driver ───────────────────────────────────────────────────────────────────


def validate(root: Path, arc_root: Path | None, python: str | None, strict: bool) -> Report:
    report = Report()
    snippets = discover(root) if root.is_dir() else []
    report.examined = len(snippets)
    if not snippets:
        report.defects.append(f"No snippets found under {root}")
        return report
    valid = [s for s in snippets if check_contract(s, report) and check_code(s, report)]
    check_coverage({s.id for s in snippets}, arc_root, report)
    if python is None:
        message = f"Execution check not run: no interpreter here can import {', '.join(REQUIRED_PACKAGES)}"
        if strict:
            raise Blocked(message)
        report.notes.append(message + " (install the packages, or run `uv sync` for the repository's .venv)")
        return report
    execute(valid, python, report)
    return report


def print_report(report: Report, python: str | None) -> None:
    print(f"Examined {report.examined} Python snippet(s).")
    for note in report.notes:
        print(f"  {note}")
    if python is not None:
        print(f"  Executed {report.executed} snippet(s) with {python}, running {report.tests_run} test function(s).")
    if report.not_executed:
        print(f"  Not executed ({len(report.not_executed)}), a third-party package is not installed:")
        for entry in report.not_executed:
            print(f"    {entry}")
    if report.defects:
        print(f"{len(report.defects)} defect(s):", file=sys.stderr)
        for defect in report.defects:
            print(f"  {defect}", file=sys.stderr)
    else:
        print("Every examined snippet passed.")


def run(arguments: argparse.Namespace) -> int:
    strict = arguments.strict or os.environ.get("CI", "").lower() in ("1", "true", "yes")
    python = find_interpreter(arguments.python)
    report = validate(SNIPPETS, arc_snippets_root(), python, strict)
    print_report(report, python)
    return EXIT_DEFECTS if report.defects else EXIT_CLEAN


# ─── Self-test ────────────────────────────────────────────────────────────────

GOOD = "```python\nfrom cratis_arc import command\n\n\nprint(command)\n```\n"
PLANTED = {
    "good": GOOD,
    "two-fences": GOOD + "\n" + GOOD,
    "wrong-language": "```py\nprint(1)\n```\n",
    "prose-outside": "Some prose.\n\n" + GOOD,
    "empty-fence": "```python\n```\n",
    "syntax-error": "```python\ndef broken(:\n    pass\n```\n",
    "undefined-name": "```python\ndef f() -> None:\n    return Missing()\n```\n",
    "undefined-in-class": "```python\nclass A:\n    value = Missing\n```\n",
    "invented-api": "```python\nfrom cratis_arc import no_such_decorator\n```\n",
    "failing-test": "```python\ndef test_fails() -> None:\n    assert 1 == 2\n```\n",
    "bad-command": (
        "```python\nfrom cratis_arc import command\nfrom pydantic import BaseModel\n\n\n"
        "@command\nclass Broken(BaseModel):\n    name: str\n```\n"
    ),
    "missing-extra": "```python\nimport no_such_third_party_package\n```\n",
}
EXPECTED = {
    "two-fences": "exactly one ```python fence",
    "wrong-language": "exactly one ```python fence",
    "prose-outside": "exactly one ```python fence",
    "empty-fence": "fence is empty",
    "syntax-error": "syntax error",
    "undefined-name": "Missing",
    "undefined-in-class": "Missing",
    "only-in-arc": "there is no Python snippet",
    "missing-extra": None,  # an extra id, and not executed: checked below
}
EXECUTION_EXPECTED = {
    "invented-api": "no_such_decorator",
    "failing-test": "test_fails failed",
    "bad-command": "import failed",
}


def plant(root: Path, files: dict[str, str]) -> None:
    for snippet_id, text in files.items():
        path = root / f"{snippet_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def self_test(python_option: str | None) -> int:
    failures: list[str] = []
    python = find_interpreter(python_option)
    with tempfile.TemporaryDirectory(prefix="arc-python-snippets-self-test-") as temporary:
        folder = Path(temporary)
        root, arc_root = folder / "python", folder / "arc"
        plant(root, PLANTED)
        plant(arc_root, {i: "```csharp\n```\n" for i in PLANTED if i != "missing-extra"} | {"only-in-arc": ""})
        # The execution check builds fixtures from real snippets; give it this repository's.
        global FIXTURES
        saved = FIXTURES
        FIXTURES = {}
        try:
            report = validate(root, arc_root, python, strict=False)
        finally:
            FIXTURES = saved
        text = "\n".join(report.defects)
        for snippet_id, needle in EXPECTED.items():
            lines = [d for d in report.defects if snippet_id in d]
            if needle is not None and not any(needle in d for d in lines):
                failures.append(f"planted '{snippet_id}' was not reported with '{needle}'")
        if not any("missing-extra" in d and "no C# snippet" in d for d in report.defects):
            failures.append("the id Arc does not have was not reported")
        if any("good" in d.split(":")[0] for d in report.defects):
            failures.append(f"the clean snippet was reported:\n{text}")
        if python is not None:
            for snippet_id, needle in EXECUTION_EXPECTED.items():
                if not any(snippet_id in d and needle in d for d in report.defects):
                    failures.append(f"planted '{snippet_id}' was not reported when executed with '{needle}'")
            if not any(e.startswith("missing-extra") for e in report.not_executed):
                failures.append("a snippet needing an uninstalled third-party package was not reported as not executed")
        else:
            print("Self-test: execution plants not checked; no interpreter has the packages.")
        try:
            validate(root, arc_root, None, strict=True)
            failures.append("a strict run without the packages was not blocked")
        except Blocked:
            pass
        empty = validate(folder / "nothing", None, None, strict=False)
        if not any("No snippets found" in d for d in empty.defects):
            failures.append("finding no snippets was not a defect")
    planted_count = len(PLANTED) + 1
    if failures:
        print(f"Self-test FAILED ({len(failures)} of the planted violations went undetected):", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        return EXIT_DEFECTS
    print(f"Self-test passed: {planted_count} planted snippets, every violation detected and the clean one accepted.")
    return EXIT_CLEAN


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--strict", action="store_true", help="block instead of skipping the execution check")
    parser.add_argument("--python", help="the interpreter with the Arc packages for the execution check")
    parser.add_argument("--self-test", action="store_true", help="plant violations and prove they are detected")
    arguments = parser.parse_args()
    try:
        return self_test(arguments.python) if arguments.self_test else run(arguments)
    except Blocked as error:
        print(f"{BLOCKED_MARKER}: {error}", file=sys.stderr)
        return EXIT_BLOCKED


if __name__ == "__main__":
    sys.exit(main())
