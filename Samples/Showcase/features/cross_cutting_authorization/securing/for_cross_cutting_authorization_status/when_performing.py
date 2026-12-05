# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Performing the secured query: the cross-cutting namespace rule decides."""

from cratis_arc.testing import Scenario, user

from features.cross_cutting_authorization.securing.cross_cutting_authorization_status import (
    CrossCuttingAuthorizationStatus,
)


async def test_a_caller_with_the_role_gets_the_status(scenario: Scenario) -> None:
    secure_user = user("secure-user", "Secure User", roles=["CrossCuttingAuthorization"])

    result = await scenario.as_user(secure_user).perform(CrossCuttingAuthorizationStatus.secured)

    assert result.is_authorized
    assert result.data.message.startswith("Query authorized")


async def test_an_anonymous_caller_is_refused(scenario: Scenario) -> None:
    result = await scenario.perform(CrossCuttingAuthorizationStatus.secured)

    assert not result.is_authorized
