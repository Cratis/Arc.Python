# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""A read model an integration ships, whose client @cratis/arc already provides."""

from __future__ import annotations

from cratis_arc import query, read_model
from pydantic import BaseModel


@read_model
class Shipped(BaseModel):
    name: str

    @query
    def everything() -> list[Shipped]:
        return []


Shipped.__arc_built_in__ = True  # type: ignore[attr-defined]
