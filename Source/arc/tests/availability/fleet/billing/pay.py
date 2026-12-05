# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from cratis_arc import command
from pydantic import BaseModel


@command
class PayInvoice(BaseModel):
    """Pays an invoice; gated by the scope on the Billing feature."""

    amount: int

    def handle(self) -> int:
        return self.amount
