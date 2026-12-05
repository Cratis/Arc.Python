# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from datetime import timedelta

from cratis_arc.wire import bind, encode
from pydantic import BaseModel


class Address(BaseModel):
    street_name: str


class Booking(BaseModel):
    home_address: Address
    stops: list[Address]
    duration: timedelta
    pause: timedelta | None = None


def test_nested_camel_case_keys_and_timespans_bind_and_round_trip() -> None:
    payload = {
        "homeAddress": {"streetName": "Main"},
        "stops": [{"StreetName": "First"}],
        "duration": "365.08:00:00.5",
        "pause": "-00:00:30",
    }

    booking = Booking.model_validate(bind(Booking, payload))

    assert booking.home_address.street_name == "Main"
    assert booking.stops[0].street_name == "First"
    assert booking.duration == timedelta(days=365, hours=8, milliseconds=500)
    assert booking.pause == timedelta(seconds=-30)
    assert Booking.model_validate(bind(Booking, encode(booking))) == booking
