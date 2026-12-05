# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Testing commands and queries in process, through the real pipelines.

>>> scenario = Scenario(arc)                                   # doctest: +SKIP
>>> result = await scenario.execute(RegisterAuthor(name="Ada"))  # doctest: +SKIP
>>> result.is_success                                          # doctest: +SKIP
True

Each call goes through availability, filters, authorization, binding (a JSON round trip of the command),
validation, ``provide`` and ``handle``, exactly as over HTTP. Integrations swap their stores for in-memory ones in
their own testing modules.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from .application import Arc
from .context import ArcContext, Claim, Principal, QueryContext
from .results import CommandResult, Paging, QueryResult, SortDirection, Sorting

__all__ = ["Scenario", "user"]


def user(
    id: str = "test-user",
    name: str = "Test User",
    roles: Sequence[str] = (),
    claims: Sequence[tuple[str, str]] = (),
) -> Principal:
    """An authenticated principal for a scenario."""
    return Principal(
        id=id,
        name=name,
        roles=tuple(roles),
        claims=tuple(Claim(t, v) for t, v in claims),
        is_authenticated=True,
    )


class Scenario:
    """Runs commands and queries of an application as a given caller in a given tenant."""

    def __init__(self, arc: Arc, *, principal: Principal | None = None, tenant_id: str | None = None) -> None:
        self.arc = arc.build()
        self.principal = principal
        self.tenant_id = tenant_id

    def as_user(self, principal: Principal) -> Scenario:
        """The same scenario, run by ``principal``."""
        return Scenario(self.arc, principal=principal, tenant_id=self.tenant_id)

    def in_tenant(self, tenant_id: str) -> Scenario:
        """The same scenario, in ``tenant_id``."""
        return Scenario(self.arc, principal=self.principal, tenant_id=tenant_id)

    def context(self, query: QueryContext | None = None) -> ArcContext:
        return self.arc.context(
            principal=self.principal, tenant_id=self.tenant_id, correlation_id=uuid.uuid4(), query=query
        )

    async def execute(self, command: Any) -> CommandResult:
        """Execute a command instance through the whole command pipeline."""
        return await self.arc.execute(command, self.context())  # type: ignore[no-any-return]

    async def validate(self, command: Any) -> CommandResult:
        """Run authorization and validation only, like ``POST <route>/validate``."""
        from .wire import encode

        descriptor = self.arc.command_for(type(command))
        return await self.arc.command_pipeline.execute(
            descriptor, encode(command), self.context(), validate_only=True
        )

    async def perform(
        self,
        query: Any,
        *,
        page: int = 0,
        page_size: int = 0,
        sort_by: str = "",
        sort_direction: str = "asc",
        **arguments: Any,
    ) -> QueryResult:
        """Perform a query: its function (``Author.all_authors``) or fully qualified name. For an observable query
        the result is its current snapshot (``is_ready`` is false before the first value)."""
        query_context = QueryContext(
            paging=Paging(page, page_size),
            sorting=Sorting(sort_by, SortDirection.parse(sort_direction) or SortDirection.ASCENDING),
        )
        return await self.arc.perform(query, self.context(query_context), **arguments)  # type: ignore[no-any-return]
