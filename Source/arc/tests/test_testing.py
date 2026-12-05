from cratis_arc import Arc, ArcOptions
from cratis_arc.testing import Scenario, user

from .fixtures.library.authors import listing, registration


def arc() -> Arc:
    return Arc("Library", packages=["tests.fixtures.library"], options=ArcOptions(segments_to_skip=3))


async def test_scenario_runs_command_and_query() -> None:
    registration.REGISTERED.clear()
    scenario = Scenario(arc())
    assert (await scenario.execute(registration.RegisterAuthor(name="Ada"))).is_success
    result = await scenario.perform(listing.Author.all_authors)
    assert [a.name for a in result.data] == ["Ada"]


async def test_scenario_honours_roles() -> None:
    import uuid

    command = registration.RemoveAuthor(id=registration.AuthorId(uuid.uuid4()))
    scenario = Scenario(arc())
    assert not (await scenario.execute(command)).is_authorized
    assert (await scenario.as_user(user(roles=["Admin"])).execute(command)).is_success
