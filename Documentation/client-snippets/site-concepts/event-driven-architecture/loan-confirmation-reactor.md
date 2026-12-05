```python
from dataclasses import dataclass
from datetime import date

from cratis_chronicle import EventContext, event_type, reactor


@event_type
@dataclass
class BookBorrowed:
    member_email: str
    due_date: date


@reactor
class LoanConfirmationReactor:
    async def borrowed(self, event: BookBorrowed, context: EventContext) -> None:
        await self.send_confirmation(event.member_email, event.due_date)

    async def send_confirmation(self, email: str, due_date: date) -> None: ...
```
