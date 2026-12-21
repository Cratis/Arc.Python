# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""ARCCHR0041: writes to a Chronicle-backed read model are found; everything else is left alone."""

from __future__ import annotations

from pathlib import Path

import pytest
from cratis_arc_mongodb.read_model_writes import check_paths, main

HEADER = """
from cratis_arc import command
from cratis_chronicle import projection, read_model, reducer
from cratis_arc_mongodb import Collection, MongoDB
from pymongo import AsyncMongoClient


@read_model
class Order: ...


class Customer: ...


class Invoice: ...


class Plain: ...


@projection(Customer)
class CustomerProjection: ...


@reducer(read_model=Invoice)
class InvoiceReducer: ...
"""


def findings_for(tmp_path: Path, body: str, name: str = "app.py") -> list[str]:
    (tmp_path / name).write_text(HEADER + body, encoding="utf-8")
    return [f"{finding.method}:{finding.model}" for finding in check_paths([tmp_path])]


def test_reports_a_write_to_a_read_model_parameter(tmp_path: Path) -> None:
    body = "async def handle(orders: Collection[Order]):\n    await orders.insert(Order())\n"

    assert findings_for(tmp_path, body) == ["insert:Order"]


def test_reports_every_collection_write(tmp_path: Path) -> None:
    body = "async def handle(orders: Collection[Order]):\n" + "".join(
        f"    await orders.{name}(1)\n"
        for name in ("insert", "insert_many", "upsert", "replace", "update", "delete", "delete_many")
    )

    assert len(findings_for(tmp_path, body)) == 7


def test_reports_a_model_named_by_a_projection(tmp_path: Path) -> None:
    body = "async def handle(customers: Collection[Customer]):\n    await customers.delete(1)\n"

    assert findings_for(tmp_path, body) == ["delete:Customer"]


def test_reports_a_model_named_by_a_reducer_keyword(tmp_path: Path) -> None:
    body = "async def handle(invoices: Collection[Invoice]):\n    await invoices.delete_many()\n"

    assert findings_for(tmp_path, body) == ["delete_many:Invoice"]


@pytest.mark.parametrize(
    ("import_line", "decorator"),
    [
        ("from cratis_chronicle import model_bound", "model_bound"),
        ("from cratis_chronicle.model_bound import model_bound as bound", "bound(id='inventory')"),
    ],
)
def test_reports_a_model_bound_read_model(tmp_path: Path, import_line: str, decorator: str) -> None:
    body = (
        f"{import_line}\n@{decorator}\nclass Inventory: ...\n"
        "async def handle(inventory: Collection[Inventory]):\n    await inventory.delete_many()\n"
    )

    assert findings_for(tmp_path, body) == ["delete_many:Inventory"]


def test_reports_a_model_with_class_level_from_event(tmp_path: Path) -> None:
    body = (
        "from cratis_chronicle import from_event\n"
        "@from_event(StockAdded)\nclass Inventory: ...\n"
        "async def handle(inventory: Collection[Inventory]):\n    await inventory.delete_many()\n"
    )

    assert findings_for(tmp_path, body) == ["delete_many:Inventory"]


@pytest.mark.parametrize(
    ("import_line", "decorator"),
    [
        ("import cratis_chronicle.projections", "cratis_chronicle.projections.projection"),
        ("import cratis_chronicle as chronicle", "chronicle.projections.projection"),
        ("from cratis_chronicle import projections as projections_module", "projections_module.projection"),
    ],
)
def test_reports_a_model_named_by_a_qualified_projection(tmp_path: Path, import_line: str, decorator: str) -> None:
    body = (
        f"{import_line}\nclass Inventory: ...\n@{decorator}(Inventory)\nclass InventoryProjection: ...\n"
        "async def handle(inventory: Collection[Inventory]):\n    await inventory.delete_many()\n"
    )

    assert findings_for(tmp_path, body) == ["delete_many:Inventory"]


def test_reports_a_projection_declared_in_another_file(tmp_path: Path) -> None:
    (tmp_path / "projections.py").write_text(
        "from cratis_chronicle import projection\n\n\n@projection(Shipment)\nclass ShipmentProjection: ...\n",
        encoding="utf-8",
    )
    (tmp_path / "commands.py").write_text(
        "from cratis_arc_mongodb import Collection\n\n\nasync def handle(shipments: Collection[Shipment]):\n"
        "    await shipments.insert(1)\n",
        encoding="utf-8",
    )

    assert [f.method for f in check_paths([tmp_path])] == ["insert"]


def test_reports_the_driver_collection_from_get(tmp_path: Path) -> None:
    body = "async def handle(orders: Collection[Order]):\n    await (await orders.get()).insert_one({})\n"

    assert findings_for(tmp_path, body) == ["insert_one:Order"]


def test_reports_a_collection_resolved_by_model(tmp_path: Path) -> None:
    body = (
        "async def job(mongodb: MongoDB):\n"
        "    orders = mongodb.collection(Order, tenant='acme')\n"
        "    await orders.delete(1)\n"
        "    await mongodb.collection(Order).insert(Order())\n"
    )

    assert findings_for(tmp_path, body) == ["delete:Order", "insert:Order"]


def test_reports_an_annotated_attribute(tmp_path: Path) -> None:
    body = (
        "class Service:\n"
        "    def __init__(self, orders: Collection[Order]):\n"
        "        self.orders: Collection[Order] = orders\n"
        "    async def clear(self):\n"
        "        await self.orders.delete_many()\n"
    )

    assert findings_for(tmp_path, body) == ["delete_many:Order"]


def test_ignores_reads(tmp_path: Path) -> None:
    body = (
        "async def handle(orders: Collection[Order]):\n"
        "    await orders.find({})\n    await orders.find_by_id(1)\n    await orders.count()\n"
        "    await (await orders.get()).find_one({})\n"
    )

    assert findings_for(tmp_path, body) == []


def test_ignores_a_model_chronicle_does_not_back(tmp_path: Path) -> None:
    body = "async def handle(plain: Collection[Plain]):\n    await plain.insert(Plain())\n"

    assert findings_for(tmp_path, body) == []


def test_ignores_a_collection_that_is_not_the_arc_collection(tmp_path: Path) -> None:
    body = "async def handle(orders: list[Order], other: Other[Order]):\n    orders.insert(0, 1)\n    other.insert(1)\n"

    assert findings_for(tmp_path, body) == []


def test_ignores_a_read_model_decorator_from_another_package(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text(
        "from other import read_model\nfrom cratis_arc_mongodb import Collection\n\n\n"
        "@read_model\nclass Order: ...\n\n\n"
        "async def handle(orders: Collection[Order]):\n    await orders.insert(1)\n",
        encoding="utf-8",
    )

    assert check_paths([tmp_path]) == []


def test_ignores_a_line_with_a_noqa(tmp_path: Path) -> None:
    body = "async def handle(orders: Collection[Order]):\n    await orders.insert(Order())  # noqa: ARCCHR0041\n"

    assert findings_for(tmp_path, body) == []


def test_exits_non_zero_unless_warning_only(tmp_path: Path, capsys) -> None:
    findings_for(tmp_path, "async def handle(orders: Collection[Order]):\n    await orders.insert(1)\n")

    assert main([str(tmp_path)]) == 1
    assert "ARCCHR0041" in capsys.readouterr().out
    assert main([str(tmp_path), "--warn"]) == 0


def test_a_path_that_does_not_exist_fails_even_when_warning_only(tmp_path: Path, capsys) -> None:
    missing = tmp_path / "no_such_dir"

    assert main([str(missing), "--warn"]) == 2
    assert "no_such_dir" in capsys.readouterr().err


def test_a_file_that_cannot_be_parsed_is_reported_and_fails(tmp_path: Path, capsys) -> None:
    (tmp_path / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    (tmp_path / "binary.py").write_bytes(b"x = '\xff'\n")

    assert main([str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "broken.py" in error
    assert "binary.py" in error
    assert main([str(tmp_path), "--warn"]) == 0


def test_a_rebound_local_follows_its_last_binding(tmp_path: Path) -> None:
    body = (
        "async def job(mongodb: MongoDB):\n"
        "    c = mongodb.collection(Order)\n"
        "    c = mongodb.collection(Plain)\n"
        "    await c.insert(1)\n"
        "    c = mongodb.collection(Order)\n"
        "    await c.delete(1)\n"
    )

    assert findings_for(tmp_path, body) == ["delete:Order"]


def test_reports_a_write_when_a_plain_rebinding_may_not_run(tmp_path: Path) -> None:
    body = (
        "async def job(mongodb: MongoDB, use_plain: bool):\n"
        "    c = mongodb.collection(Order)\n"
        "    if use_plain:\n"
        "        c = mongodb.collection(Plain)\n"
        "        await c.insert(1)\n"
        "    raw = await c.get()\n"
        "    await raw.delete_one({})\n"
    )

    assert findings_for(tmp_path, body) == ["delete_one:Order"]


def test_reports_writes_to_the_possible_models_from_both_branches(tmp_path: Path) -> None:
    body = (
        "async def job(mongodb: MongoDB, use_customers: bool):\n"
        "    c = mongodb.collection(Order)\n"
        "    if use_customers:\n"
        "        c = mongodb.collection(Customer)\n"
        "        await c.insert(1)\n"
        "    else:\n"
        "        await c.delete(1)\n"
        "    await c.upsert(1)\n"
    )

    assert findings_for(tmp_path, body) == ["insert:Customer", "delete:Order", "upsert:Customer", "upsert:Order"]


def test_an_attribute_is_only_known_in_its_own_class(tmp_path: Path) -> None:
    body = (
        "async def helper(orders: Collection[Order]):\n"
        "    local: Collection[Order] = orders\n"
        "class Service:\n"
        "    async def clear(self):\n"
        "        await self.local.delete_many()\n"
        "class Owner:\n"
        "    orders: Collection[Order]\n"
        "    async def clear(self):\n"
        "        await self.orders.delete_many()\n"
    )

    assert findings_for(tmp_path, body) == ["delete_many:Order"]


def test_reports_the_driver_collection_bound_from_get(tmp_path: Path) -> None:
    body = "async def handle(orders: Collection[Order]):\n    raw = await orders.get()\n    await raw.insert_one({})\n"

    assert findings_for(tmp_path, body) == ["insert_one:Order"]


def test_reports_a_write_through_an_overlay(tmp_path: Path) -> None:
    body = "async def handle(orders: Collection[Order], overlay):\n    await orders.through(overlay).insert(1)\n"

    assert findings_for(tmp_path, body) == ["insert:Order"]


def test_reports_an_optional_collection(tmp_path: Path) -> None:
    body = (
        "from typing import Optional\n"
        "async def handle(a: Collection[Order] | None, b: Optional[Collection[Customer]]):\n"
        "    await a.insert(1)\n"
        "    await b.delete(1)\n"
    )

    assert findings_for(tmp_path, body) == ["insert:Order", "delete:Customer"]


def test_a_noqa_on_the_last_line_of_a_call_is_honoured(tmp_path: Path) -> None:
    body = (
        "async def handle(orders: Collection[Order]):\n"
        "    await orders.insert(\n"
        "        Order(),\n"
        "    )  # noqa: ARCCHR0041\n"
    )

    assert findings_for(tmp_path, body) == []
