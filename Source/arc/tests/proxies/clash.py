# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""A query named like its read model, in the same folder."""

from __future__ import annotations

from cratis_arc import query, read_model
from pydantic import BaseModel


@read_model
class Twice(BaseModel):
    name: str

    @query
    def twice() -> list[Twice]:
        return []
