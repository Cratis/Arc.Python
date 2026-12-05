# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Generates the fixture application's proxies into ContractTests/TypeScript/generated."""

from __future__ import annotations

import sys
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))

from cratis_arc.proxies import generate_proxies  # noqa: E402

from contract_app.app import arc  # noqa: E402

output = here / "TypeScript" / "generated"
result = generate_proxies(arc, output)
print(f"{len(result.written)} written, {len(result.unchanged)} unchanged, {len(result.removed)} removed in {output}")
