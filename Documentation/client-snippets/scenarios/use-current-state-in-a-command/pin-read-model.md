```python
from decimal import Decimal

from cratis_arc import Arc
from cratis_arc_chronicle import Chronicle
from cratis_arc_chronicle.testing import CommandScenario, FakeEventStores

from myapp.ledgers import AccountBalance, AccountId, FundsWithdrawn
from myapp.ledgers.commands import WithdrawFunds


async def test_withdrawing_from_an_account_with_funds() -> None:
    arc = Arc("Bank", packages=["myapp.ledgers.commands"]).use(Chronicle(event_stores=FakeEventStores()))
    scenario = CommandScenario(arc)
    account_id = AccountId.new()
    scenario.given_read_model(AccountBalance, account_id, AccountBalance(balance=Decimal("150")))

    await scenario.execute(WithdrawFunds(account_id=account_id, amount=Decimal("50")))

    scenario.should_have_appended(FundsWithdrawn(Decimal("50"), Decimal("100")), event_source_id=account_id)
```
