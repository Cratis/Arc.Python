# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Query health: the live connections and subscriptions of the observable query hubs.

``/.cratis/queries/health`` serves it as an observable query (HTTP snapshot, Server-Sent Events, WebSocket, and the
hubs under :data:`QUERY_HEALTH_NAME`). It reports connection and subscription identifiers, remote addresses, user
agents and user identities, so outside Development it requires an authenticated caller, as Arc on .NET does.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .observable import ObservableSubject
from .wire import encode

if TYPE_CHECKING:
    from .context import ArcContext

__all__ = [
    "QUERY_HEALTH_NAME",
    "QUERY_HEALTH_ROUTE",
    "QueryHealthOptions",
    "QueryHealthTracker",
    "SubscriptionClientInfo",
    "SubscriptionMetadata",
]

QUERY_HEALTH_ROUTE = "/.cratis/queries/health"
QUERY_HEALTH_NAME = "Cratis.Arc.Queries.QueryHealth.ObserveHealth"
"""The fully qualified query name the hubs accept for the health query, the same as Arc on .NET."""


@dataclass
class QueryHealthOptions:
    """Who may read query health.

    Args:
        require_authentication: ``None`` requires an authenticated caller outside Development only.
        roles: When set, the caller must be authenticated and hold one of them, in every environment.
    """

    require_authentication: bool | None = None
    roles: tuple[str, ...] = ()

    def requires_authentication(self, is_development: bool) -> bool:
        if self.roles:
            return True
        return (not is_development) if self.require_authentication is None else self.require_authentication

    def allows(self, context: ArcContext) -> bool:
        """Whether the caller of ``context`` may read query health."""
        if not self.requires_authentication(context.arc.options.is_development):
            return True
        principal = context.principal
        if not principal.is_authenticated:
            return False
        return not self.roles or any(principal.is_in_role(role) for role in self.roles)


@dataclass(frozen=True)
class SubscriptionClientInfo:
    """Who holds a subscription."""

    protocol: str
    remote_ip_address: str | None = None
    user_agent: str | None = None
    user_id: str | None = None


@dataclass
class SubscriptionMetadata:
    """One subscription of a hub connection."""

    subscription_id: str
    query_identifier: str
    client_info: SubscriptionClientInfo
    connected_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))
    last_ping_sent_at: dt.datetime | None = None
    last_pong_received_at: dt.datetime | None = None
    last_data_served_at: dt.datetime | None = None

    @property
    def read_model_type(self) -> str:
        return self.query_identifier.rpartition(".")[0] or self.query_identifier

    def to_wire(self) -> dict[str, Any]:
        return {
            "subscriptionId": self.subscription_id,
            "queryIdentifier": self.query_identifier,
            "readModelType": self.read_model_type,
            "connectedAt": encode(self.connected_at),
            "clientInfo": encode(self.client_info),
            "lastPingSentAt": encode(self.last_ping_sent_at),
            "lastPongReceivedAt": encode(self.last_pong_received_at),
            "lastDataServedAt": encode(self.last_data_served_at),
        }


@dataclass
class _Connection:
    connection_id: str
    protocol: str
    established_at: dt.datetime
    subscriptions: dict[str, SubscriptionMetadata] = field(default_factory=dict)


class QueryHealthTracker:
    """Tracks the subscriptions of the hubs and publishes a health snapshot whenever they change.

    Recording that data was served or a ping was sent updates the timestamps without publishing, so a subscriber to
    the health query does not feed itself; the next structural change carries them.
    """

    def __init__(self) -> None:
        self._connections: dict[str, _Connection] = {}
        self.subject: ObservableSubject[dict[str, Any]] = ObservableSubject(self.snapshot())

    def register_subscription(self, connection_id: str, protocol: str, metadata: SubscriptionMetadata) -> None:
        connection = self._connections.get(connection_id)
        if connection is None:
            connection = _Connection(connection_id, protocol, dt.datetime.now(dt.UTC))
            self._connections[connection_id] = connection
        connection.subscriptions[metadata.subscription_id] = metadata
        self._publish()

    def unregister_subscription(self, connection_id: str, subscription_id: str) -> None:
        connection = self._connections.get(connection_id)
        if connection is not None and connection.subscriptions.pop(subscription_id, None) is not None:
            self._publish()

    def record_data_served(self, connection_id: str, subscription_id: str) -> None:
        metadata = self._metadata(connection_id, subscription_id)
        if metadata is not None:
            metadata.last_data_served_at = dt.datetime.now(dt.UTC)

    def record_ping_sent(self, connection_id: str) -> None:
        connection = self._connections.get(connection_id)
        if connection is not None:
            now = dt.datetime.now(dt.UTC)
            for metadata in connection.subscriptions.values():
                metadata.last_ping_sent_at = now

    def record_pong_received(self, connection_id: str) -> None:
        connection = self._connections.get(connection_id)
        if connection is not None:
            now = dt.datetime.now(dt.UTC)
            for metadata in connection.subscriptions.values():
                metadata.last_pong_received_at = now

    def remove_connection(self, connection_id: str) -> None:
        if self._connections.pop(connection_id, None) is not None:
            self._publish()

    def snapshot(self) -> dict[str, Any]:
        """The health document, shaped as ``QueryHealth`` of Arc on .NET."""
        connections = list(self._connections.values())
        by_query: dict[str, list[dict[str, Any]]] = {}
        for connection in connections:
            for metadata in connection.subscriptions.values():
                subscriber = {
                    "connectionId": connection.connection_id,
                    "protocol": connection.protocol,
                    **{k: v for k, v in metadata.to_wire().items() if k not in ("queryIdentifier", "readModelType")},
                }
                by_query.setdefault(metadata.query_identifier, []).append(subscriber)
        return {
            "connections": [
                {
                    "connectionId": c.connection_id,
                    "protocol": c.protocol,
                    "establishedAt": encode(c.established_at),
                    "subscriptions": [m.to_wire() for m in c.subscriptions.values()],
                }
                for c in connections
            ],
            "totalConnections": len(connections),
            "totalSubscriptions": sum(len(c.subscriptions) for c in connections),
            "querySubscriptions": [
                {"queryName": name, "totalSubscriptions": len(subscribers), "subscribers": subscribers}
                for name, subscribers in by_query.items()
            ],
        }

    def _metadata(self, connection_id: str, subscription_id: str) -> SubscriptionMetadata | None:
        connection = self._connections.get(connection_id)
        return connection.subscriptions.get(subscription_id) if connection else None

    def _publish(self) -> None:
        self.subject.next(self.snapshot())
