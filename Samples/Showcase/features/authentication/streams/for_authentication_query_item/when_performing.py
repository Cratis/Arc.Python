# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Performing the authentication queries as an anonymous and a signed-in caller."""

from cratis_arc.testing import Scenario, user

from features.authentication.streams.authentication_query_item import AuthenticationQueryItem


async def test_an_anonymous_caller_gets_the_anonymous_stream(scenario: Scenario) -> None:
    result = await scenario.perform(AuthenticationQueryItem.anonymous)

    assert result.data.message.startswith("Anonymous stream")


async def test_an_anonymous_caller_is_refused_the_authenticated_stream(scenario: Scenario) -> None:
    result = await scenario.perform(AuthenticationQueryItem.authenticated)

    assert not result.is_authorized


async def test_a_signed_in_caller_gets_the_authenticated_stream(scenario: Scenario) -> None:
    signed_in = scenario.as_user(user("demo-user", "Demo User", roles=["User"]))

    result = await signed_in.perform(AuthenticationQueryItem.authenticated)

    assert result.data.message.startswith("Authenticated stream")
