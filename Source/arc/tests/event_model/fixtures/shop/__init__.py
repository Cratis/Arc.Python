# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: a shop whose events are any subclass of :class:`ShopEvent`."""

from cratis_arc import register_handled_type
from pydantic import BaseModel


class ShopEvent(BaseModel):
    """Base of the fixture's events."""


register_handled_type(lambda t: isinstance(t, type) and issubclass(t, ShopEvent) and t is not ShopEvent)
