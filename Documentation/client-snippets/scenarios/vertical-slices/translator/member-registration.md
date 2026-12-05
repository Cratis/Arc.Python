```python
# library/members/registration.py
from dataclasses import dataclass

from cratis_arc import command
from cratis_chronicle import event_type
from pydantic import BaseModel

from library.members import MemberId, MemberName


@event_type
@dataclass
class MemberRegistered:
    """Records a member's registration in the Library."""

    first_name: MemberName
    last_name: MemberName


@command
class RegisterMember(BaseModel):
    first_name: MemberName
    last_name: MemberName

    def provide(self) -> MemberId:
        return MemberId.new()

    def handle(self, member_id: MemberId) -> tuple[MemberId, MemberRegistered]:
        return member_id, MemberRegistered(self.first_name, self.last_name)
```
