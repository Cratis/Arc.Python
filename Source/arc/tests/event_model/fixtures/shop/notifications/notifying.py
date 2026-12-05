# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: a reactor the contributor below adds to the model, as the Chronicle integration would."""

from uuid import UUID

from cratis_arc.event_model import EventModelContribution, EventTypeContribution, ReactorContribution

from .. import ShopEvent
from ..orders.placing import OrderPlaced
from ..orders.shipping import OrderShipped


class CustomerNotified(ShopEvent):
    order_id: UUID


class NotifyCustomer:
    """Tells the customer the order is on its way."""


def contribute(_: object) -> EventModelContribution:
    return EventModelContribution(
        event_types=[EventTypeContribution(OrderPlaced, id="order-placed", tags=("orders",))],
        reactors=[ReactorContribution(NotifyCustomer, handles=(OrderShipped,), emits=(CustomerNotified,))],
    )
