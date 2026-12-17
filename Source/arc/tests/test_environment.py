# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import logging

import pytest
from cratis_arc import Arc, ArcOptions
from starlette.testclient import TestClient


@pytest.fixture(autouse=True)
def clear_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("CRATIS_ENVIRONMENT", "ARC_ENVIRONMENT", "ASPNETCORE_ENVIRONMENT", "ENVIRONMENT"):
        monkeypatch.delenv(variable, raising=False)


@pytest.mark.parametrize(
    ("variable", "value", "expected_environment", "is_development"),
    [
        ("ENVIRONMENT", "development", "Production", False),
        ("ASPNETCORE_ENVIRONMENT", "Development", "Production", False),
        ("CRATIS_ENVIRONMENT", "Development", "Development", True),
        ("ARC_ENVIRONMENT", "Development", "Development", True),
    ],
)
def test_only_arc_environment_variables_select_development(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str, expected_environment: str, is_development: bool
) -> None:
    monkeypatch.setenv(variable, value)

    options = ArcOptions()

    assert options.environment == expected_environment
    assert options.is_development == is_development


@pytest.mark.parametrize(("environment", "warning_count"), [("Development", 1), ("Production", 0)])
def test_development_warns_once_at_startup(
    caplog: pytest.LogCaptureFixture, environment: str, warning_count: int
) -> None:
    arc = Arc(packages=["tests.fixtures.library"], options=ArcOptions(environment=environment))
    caplog.set_level(logging.WARNING, logger="cratis_arc")

    with TestClient(arc.asgi()) as client:
        warnings = [r for r in caplog.records if r.name == "cratis_arc" and r.levelno == logging.WARNING]
        assert len(warnings) == warning_count
        caplog.clear()

        client.get("/.cratis/commands")
        client.get("/.cratis/commands")
    arc.asgi()

    assert not any(r.name == "cratis_arc" and r.levelno == logging.WARNING for r in caplog.records)
