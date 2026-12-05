# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: an incomplete model."""

from cratis_arc import command
from pydantic import BaseModel


@command
class Ping(BaseModel):
    def handle(self) -> None:
        return None
