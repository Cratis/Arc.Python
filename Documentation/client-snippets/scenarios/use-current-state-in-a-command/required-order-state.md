```python
from cratis_arc import ValidationResult, validator

from myapp.orders import OrderReadModel, OrderStatus, SubmitOrder


# A required read model: when the order does not exist, the command fails with `dependencyUnavailable`.
@validator(SubmitOrder)
def order_is_ready(command: SubmitOrder, order: OrderReadModel) -> ValidationResult | None:
    if order.status != OrderStatus.READY_FOR_SUBMISSION:
        return ValidationResult.error("Only orders that are ready for submission can be submitted.")
    return None
```
