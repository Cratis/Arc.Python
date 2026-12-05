# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Running the secured command: the cross-cutting namespace rule decides."""

from cratis_arc.testing import Scenario, user

from features.cross_cutting_authorization.securing.run_secured_command import RunSecuredCommand

DEMO_USER = user("demo-user", "Demo User", roles=["User"])
SECURE_USER = user("secure-user", "Secure User", roles=["User", "CrossCuttingAuthorization"])


async def test_a_caller_with_the_role_runs_it(scenario: Scenario) -> None:
    result = await scenario.as_user(SECURE_USER).execute(RunSecuredCommand(message="Hello"))

    assert result.is_success
    assert result.response.endswith("— Hello")


async def test_a_caller_without_the_role_is_refused(scenario: Scenario) -> None:
    result = await scenario.as_user(DEMO_USER).execute(RunSecuredCommand(message="Hello"))

    assert not result.is_authorized
