# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from cratis_arc import query, read_model
from cratis_arc.availability import available
from pydantic import BaseModel


@read_model
class Vessel(BaseModel):
    name: str

    @query
    def all_vessels() -> list["Vessel"]:
        return [Vessel(name="Aurora")]

    @available(for_="Admin")
    @query
    def admin_vessels() -> list["Vessel"]:
        return [Vessel(name="Secret")]

    @query
    @available(not_="Preview")
    def without_preview() -> list["Vessel"]:
        return [Vessel(name="Stable")]
