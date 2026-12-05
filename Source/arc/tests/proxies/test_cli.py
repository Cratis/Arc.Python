# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from pathlib import Path

import pytest
from cratis_arc import build
from cratis_arc.application import Arc
from cratis_arc.cli import main

APP = "tests.proxies.shop.app:create"


def test_proxies_command_generates_into_the_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["proxies", "--app", APP, "--output", str(tmp_path), "--segments-to-skip", "4"]) == 0
    assert (tmp_path / "Placing/PlaceOrder.ts").exists()
    assert "written" in capsys.readouterr().out


def test_an_unknown_application_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["proxies", "--app", "tests.proxies.shop.app", "--output", "x"]) == 1
    assert "module:attribute" in capsys.readouterr().err


def test_build_reads_pyproject_and_runs_registered_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.cratis-arc]\napp = "{APP}"\nproxies = "web/api"\nsegments_to_skip = 3\ncustom = "yes"\n'
    )
    (tmp_path / "nested").mkdir()
    monkeypatch.chdir(tmp_path / "nested")
    seen: list[tuple[Arc, build.BuildOptions]] = []
    monkeypatch.setitem(build._STEPS, "test-step", lambda arc, options: seen.append((arc, options)) or "done")

    # Only these steps: the event model step writes beside the application's source.
    assert main(["build", "--step", "proxies", "--step", "test-step"]) == 0

    assert (tmp_path / "web/api/Orders/Placing/PlaceOrder.ts").exists()
    ((_, options),) = seen
    assert options.root == tmp_path and options.settings["custom"] == "yes"
    out = capsys.readouterr().out
    assert "proxies: Proxies in" in out and "test-step: done" in out


def test_build_loads_the_steps_of_the_integrations() -> None:
    assert {"proxies", "event-model", "availability"} <= set(build.registered_build_steps())


def test_build_refuses_an_unknown_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["build", "--app", APP, "--step", "nope"]) == 1


def test_routes_prints_commands_and_queries(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["routes", "--app", APP]) == 0
    out = capsys.readouterr().out
    assert "/api/orders/placing/place-order" in out and "(observable)" in out
