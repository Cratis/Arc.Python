```python
from cratis_arc import IdentityContext, IdentityDetails, identity_details_provider
from cratis_arc_mongodb import Collection

from library.identity import LibraryIdentity, Member


@identity_details_provider(details=LibraryIdentity)
async def library_identity(context: IdentityContext, members: Collection[Member]) -> IdentityDetails:
    # Look the user up in your own data, keyed by the provider's id.
    member = await members.find_one({"subject": context.id})
    if member is None:
        return IdentityDetails(LibraryIdentity.NONE, is_user_authorized=False)  # /.cratis/me rejects this result

    return IdentityDetails(LibraryIdentity(id=member.id, role=member.role, name=member.name))
```
