# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""The contract application."""

from cratis_arc import Arc, ArcOptions

arc = Arc("Contracts", packages=["contract_app"], options=ArcOptions(segments_to_skip=1, environment="Development"))
