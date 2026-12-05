```python
# library/members/hr_integration.py
from dataclasses import dataclass

from cratis_arc import Arc
from cratis_chronicle import event_type, reactor

from library.members import MemberName
from library.members.registration import RegisterMember

# ─── External Event ───────────────────────────────────────────────────────────
# The inbound adapter records this integration event in Chronicle.
# Its string fields mirror the HR payload, not Library domain concepts.


@event_type
@dataclass
class HRMemberCreated:
    """Records the staff-creation payload received from HR."""

    employee_id: str
    given_name: str
    family_name: str
    status: str


# ─── Translator Reactor ───────────────────────────────────────────────────────


# Register it so Arc is injected: arc.services.add_singleton(MemberImportReactor)
@reactor(replayable=False)
class MemberImportReactor:
    def __init__(self, arc: Arc) -> None:
        self.arc = arc

    async def hr_member_created(self, event: HRMemberCreated) -> None:
        # Only import active staff as library members
        if event.status != "ACTIVE":
            return

        result = await self.arc.execute(
            RegisterMember(first_name=MemberName(event.given_name), last_name=MemberName(event.family_name))
        )
        if not result.is_success:
            raise MemberImportFailed()


class MemberImportFailed(Exception):
    def __init__(self) -> None:
        super().__init__("Library member registration failed.")
```
