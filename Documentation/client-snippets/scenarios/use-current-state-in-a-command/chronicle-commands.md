```python
from decimal import Decimal

from cratis_arc import Result, ValidationResult, command
from pydantic import BaseModel, Field

from myapp.ledgers import AccountBalance, AccountId, FundsWithdrawn, LedgerBalance, LedgerId, LedgerSettled


@command
class SettleLedger(BaseModel):
    ledger_id: LedgerId = Field(json_schema_extra={"key": True})

    def handle(self, balance: LedgerBalance | None) -> Result[LedgerSettled, ValidationResult]:
        if balance is None:
            return Result.failure(ValidationResult.error("The ledger does not exist", ["ledger_id"]))
        return Result.success(LedgerSettled(balance.balance))


@command
class WithdrawFunds(BaseModel):
    account_id: AccountId = Field(json_schema_extra={"key": True})
    amount: Decimal

    def handle(self, balance: AccountBalance | None) -> Result[FundsWithdrawn, ValidationResult]:
        if balance is None:
            return Result.failure(ValidationResult.error("The account does not exist", ["account_id"]))
        return Result.success(FundsWithdrawn(self.amount, balance.balance - self.amount))
```
