```python
# Arc for Python has no generated-value pinning (PinGeneratedValue). Generate the value in a service
# that provide() asks for, and give the test a service that returns a fixed one.
from typing import Protocol

from cratis_arc import Arc, command
from cratis_arc.testing import Scenario
from pydantic import BaseModel

from myapp.carts import CartId


class CartIds(Protocol):
    def new(self) -> CartId: ...


@command
class AllocateCartId(BaseModel):
    def provide(self, cart_ids: CartIds) -> CartId:
        return cart_ids.new()

    def handle(self, cart_id: CartId) -> CartId:
        return cart_id


class FixedCartIds:
    def __init__(self, cart_id: CartId) -> None:
        self.cart_id = cart_id

    def new(self) -> CartId:
        return self.cart_id


async def test_allocating_a_cart_id() -> None:
    cart_id = CartId.new()
    arc = Arc("Shop", packages=[__name__])
    arc.services.add_singleton(CartIds, FixedCartIds(cart_id))

    result = await Scenario(arc).execute(AllocateCartId())

    assert result.is_success
    assert result.response == cart_id
```
