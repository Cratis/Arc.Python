# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Fixture: a command that calls a partner with the options of the rehearsal it runs in."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from cratis_arc import command
from cratis_arc.rehearsals import PerRehearsal, RehearsalContext
from pydantic import BaseModel


@dataclass
class PartnerApiOptions:
    base_url: str = ""
    timeout: int = 0


class PartnerClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.closed = False

    def close(self) -> None:
        self.closed = True


@command
class CallPartner(BaseModel):
    def handle(
        self, options: PartnerApiOptions, rehearsal: RehearsalContext, clients: PerRehearsal[PartnerClient]
    ) -> dict[str, Any]:
        return {
            "baseUrl": options.base_url,
            "timeout": options.timeout,
            "rehearsal": rehearsal.name,
            "client": clients.current.base_url,
        }
