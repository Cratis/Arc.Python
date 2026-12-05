# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The fixture application."""

from cratis_arc import Arc, ArcOptions


def create() -> Arc:
    return Arc("Shop", packages=["tests.proxies.shop"], options=ArcOptions(segments_to_skip=3))
