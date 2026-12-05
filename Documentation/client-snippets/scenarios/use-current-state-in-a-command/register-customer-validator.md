```python
from cratis_arc import ValidationResult, validator

from myapp.customers import Customer, RegisterCustomer


@validator(RegisterCustomer)
def customer_is_new(command: RegisterCustomer, customer: Customer | None) -> ValidationResult | None:
    if customer is not None:
        return ValidationResult.error("Customer is already registered.")
    return None
```
