```python
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from cratis_arc import command, concept
from pydantic import BaseModel


@concept
@dataclass(frozen=True)
class AccountName:
    value: str


@concept
@dataclass(frozen=True)
class AccountBalance:
    value: Decimal


class AccountService(Protocol):
    async def open(self, name: AccountName, initial_balance: AccountBalance) -> UUID: ...


@command
class OpenDebitAccount(BaseModel):
    name: AccountName
    initial_balance: AccountBalance

    async def handle(self, accounts: AccountService) -> UUID:
        return await accounts.open(self.name, self.initial_balance)
```
