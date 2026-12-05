```python
from cratis_arc import ValidationResult, validator

from myapp.orders import OrderReadModel, OrderStatus, SubmitOrder


@validator(SubmitOrder)
def order_can_be_submitted(command: SubmitOrder, order: OrderReadModel | None) -> ValidationResult | None:
    if order is None:
        return ValidationResult.error("Order does not exist.", ["order_id"])
    if order.status != OrderStatus.READY_FOR_SUBMISSION:
        return ValidationResult.error("Only orders that are ready for submission can be submitted.")
    return None
```
