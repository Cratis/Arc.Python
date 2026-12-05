# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: a view without events."""

from cratis_arc import read_model
from pydantic import BaseModel


@read_model
class Dashboard(BaseModel):
    total: int
