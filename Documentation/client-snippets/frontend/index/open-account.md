```python
from cratis_arc import command
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from myapp.accounts import Account, AccountHolder, AccountId


@command
class OpenAccount(BaseModel):
    id: AccountId
    owner: AccountHolder

    async def handle(self, accounts: Collection[Account]) -> None:
        await accounts.insert(Account(id=self.id, owner=self.owner))
```
