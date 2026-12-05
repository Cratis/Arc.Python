```python
from pydantic import BaseModel

from myapp.accounts import AccountId, AccountName, CustomerId


# Sent as camelCase JSON: {"accountId": ..., "name": ..., "owner": ...}
class OpenDebitAccount(BaseModel):
    account_id: AccountId
    name: AccountName
    owner: CustomerId
```
