```python
from cratis_arc import command
from pydantic import BaseModel

from myapp.orders import OrderId, OrderReadModel, ShippingQuote, ShippingRates


@command
class QuoteShipping(BaseModel):
    order_id: OrderId

    async def provide(self, order: OrderReadModel | None, rates: ShippingRates) -> ShippingQuote:
        if order is None:
            return ShippingQuote.NONE
        return await rates.quote(order.destination, order.total_weight)

    def handle(self, quote: ShippingQuote) -> ShippingQuote:
        return quote
```
