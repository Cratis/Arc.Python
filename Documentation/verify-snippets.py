# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Checks the Arc for Python documentation pages.

    python Documentation/verify-snippets.py

For every page in this folder (``client-snippets/`` excepted, it has its own validator):

* the front matter has a ``title`` and a ``description`` of 120 to 160 characters;
* every ``python`` block parses (top-level ``await`` allowed), every ``json`` block is JSON and every ``toml`` block
  is TOML;
* every relative link names a page that exists, and its ``#anchor`` a heading on that page;
* every page is listed in ``toc.yml``, and every ``toc.yml`` entry exists.

Exits non-zero and lists the problems when there are any.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKIPPED = {"client-snippets"}
FENCE = re.compile(r"^```(\w*)[^\n]*\n(.*?)^```", re.DOTALL | re.MULTILINE)
LINK = re.compile(r"\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#{2,6}\s+(.+?)\s*$", re.MULTILINE)


def pages() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.md") if not SKIPPED.intersection(p.relative_to(ROOT).parts))


def slug(heading: str) -> str:
    text = re.sub(r"`|\*|_(?=\w)|(?<=\w)_", "", heading).lower()
    text = re.sub(r"[^\w\s-]", "", text)
    return re.sub(r"\s", "-", text.strip())


def front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        return {}, text
    head, _, body = text[4:].partition("\n---\n")
    fields = {}
    for line in head.splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields, body


def without_fences(text: str) -> str:
    return FENCE.sub("", text)


def check_page(path: Path, anchors: dict[Path, set[str]]) -> list[str]:
    name = path.relative_to(ROOT).as_posix()
    problems: list[str] = []
    fields, body = front_matter(path.read_text(encoding="utf-8"))
    if not fields.get("title"):
        problems.append(f"{name}: no title in the front matter")
    description = fields.get("description", "")
    if not 120 <= len(description) <= 160:
        problems.append(f"{name}: the description is {len(description)} characters, not 120 to 160")

    for language, code in FENCE.findall(body):
        try:
            if language == "python":
                compile(code, name, "exec", flags=ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
            elif language == "json":
                json.loads(code)
            elif language == "toml":
                tomllib.loads(code)
        except (SyntaxError, ValueError) as error:
            first = code.strip().splitlines()[0] if code.strip() else ""
            problems.append(f"{name}: a {language} block does not parse ({error}): {first}")

    for target in LINK.findall(without_fences(body)):
        if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("/"):
            continue
        file, _, anchor = target.partition("#")
        linked = (path.parent / file).resolve() if file else path
        if linked not in anchors:
            problems.append(f"{name}: links to {target}, which is not a page")
        elif anchor and anchor not in anchors[linked]:
            problems.append(f"{name}: links to {target}, which is not a heading there")
    return problems


def check_toc(all_pages: list[Path]) -> list[str]:
    toc = ROOT / "toc.yml"
    if not toc.is_file():
        return ["toc.yml is missing"]
    listed = {(ROOT / m).resolve() for m in re.findall(r"href:\s*(\S+)", toc.read_text(encoding="utf-8"))}
    problems = [f"toc.yml lists {p.relative_to(ROOT)}, which does not exist" for p in sorted(listed) if not p.is_file()]
    problems += [f"{p.relative_to(ROOT)} is not in toc.yml" for p in all_pages if p not in listed]
    return problems


def main() -> int:
    all_pages = pages()
    anchors = {p: {slug(h) for h in HEADING.findall(without_fences(p.read_text(encoding="utf-8")))} for p in all_pages}
    problems = [problem for page in all_pages for problem in check_page(page, anchors)] + check_toc(all_pages)
    for problem in problems:
        print(problem)
    print(f"{len(all_pages)} pages checked, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
