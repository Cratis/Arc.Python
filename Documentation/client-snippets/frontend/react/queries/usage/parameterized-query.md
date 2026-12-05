```python
from __future__ import annotations

import re

from cratis_arc import query, read_model
from cratis_arc_mongodb import Collection
from pydantic import BaseModel

from myapp.accounts import AccountId, AccountName


@read_model
class DebitAccount(BaseModel):
    id: AccountId
    name: AccountName

    # GET /api/accounts/debit-account/starting-with?filter=...
    @query
    async def starting_with(accounts: Collection[DebitAccount], filter: str | None = None) -> list[DebitAccount]:
        return await accounts.find({"name": {"$regex": f"^{re.escape(filter or '')}"}})
```
