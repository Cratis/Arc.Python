# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""A read model with a single observable value and a module-level query."""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel

from cratis_arc import Observable, ObservableSubject, query, read_model

STATISTICS: ObservableSubject[CatalogStatistics] = ObservableSubject()


@read_model
class CatalogStatistics(BaseModel):
    total: int
    updated_at: dt.datetime
    per_category: dict[str, int] = {}

    @query
    def observe() -> Observable[CatalogStatistics]:
        """The statistics, pushed when they change."""
        return STATISTICS

    @query
    def for_day(day: dt.date) -> CatalogStatistics:
        return CatalogStatistics(total=0, updated_at=dt.datetime.now(dt.UTC))
