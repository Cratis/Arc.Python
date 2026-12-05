# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""TypeScript proxies for ``@cratis/arc`` and ``@cratis/arc.react``, generated from an Arc application.

    from cratis_arc.proxies import generate_proxies

    result = generate_proxies(arc, "frontend/src/api")

Or from the command line: ``cratis-arc proxies --app library.app:arc --output frontend/src/api``.
"""

from .generator import GenerationResult, ProxyFile, body_hash, generate_proxies, render_proxies
from .typescript import ProxyGenerationError

__all__ = ["GenerationResult", "ProxyFile", "ProxyGenerationError", "body_hash", "generate_proxies", "render_proxies"]
