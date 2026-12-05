# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Concepts and enums shared by the catalog."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from uuid import UUID

from cratis_arc import concept


@concept
@dataclass(frozen=True)
class ProductId:
    value: UUID


@concept
@dataclass(frozen=True)
class Sku:
    value: str


class Category(enum.IntEnum):
    """What kind of product it is."""

    HARDWARE = 0
    SOFTWARE = 1
    SERVICE_PLAN = 2


class Availability(enum.StrEnum):
    IN_STOCK = "in-stock"
    BACK_ORDERED = "back-ordered"
