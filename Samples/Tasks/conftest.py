# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixtures for the specifications of the Tasks sample."""

from __future__ import annotations

import pytest
from cratis_arc.testing import Scenario

from main import create_app


@pytest.fixture
def scenario() -> Scenario:
    """A fresh application with empty storage, run in process through the real pipelines."""
    return Scenario(create_app())
