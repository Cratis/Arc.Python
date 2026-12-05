```python
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from cratis_arc import Observable, ObservableSubject, command, concept, query, read_model
from pydantic import BaseModel


# chat/chat_persistence.py
class ChatPersistence(Protocol):
    # Loads a room's messages, oldest first.
    async def get_history(self, room_name: str) -> list[ChatMessage]: ...


# chat/chat_room.py
class ChatRoom:
    def __init__(self, history: list[ChatMessage]) -> None:
        self._history = list(history)
        self.messages: ObservableSubject[list[ChatMessage]] = ObservableSubject(list(history))

    # Called for every message that arrives from the broker.
    def receive(self, message: ChatMessage) -> None:
        self._history.append(message)
        self.messages.next(list(self._history))


# Register as a singleton: arc.services.add_singleton(ChatService)
class ChatService:
    def __init__(self, persistence: ChatPersistence) -> None:
        self._persistence = persistence
        self._rooms: dict[str, ChatRoom] = {}
        self._lock = asyncio.Lock()

    # Loads the history once, the first time a room is asked for. A failed load is not kept,
    # so the next subscriber tries again.
    async def get_chat_room(self, name: str) -> ChatRoom:
        async with self._lock:
            if name not in self._rooms:
                self._rooms[name] = ChatRoom(await self._persistence.get_history(name))
            return self._rooms[name]


# chat/chat_publisher.py
class ChatPublisher(Protocol):
    async def publish(self, envelope: ChatMessageEnvelope) -> None: ...


# chat/chat_room_page.py
@concept
@dataclass(frozen=True)
class ChatMessageId:
    value: UUID

    @staticmethod
    def new() -> ChatMessageId:
        return ChatMessageId(uuid4())


# The wire format on the broker: the message plus the room it belongs to.
class ChatMessageEnvelope(BaseModel):
    room_name: str
    id: ChatMessageId
    user: str
    sent_at: datetime
    message: str


@read_model
class ChatMessage(BaseModel):
    id: ChatMessageId
    user: str
    sent_at: datetime
    message: str

    # Every subscriber gets the room's current history, then each message the broker delivers.
    @query
    async def for_room(room_name: str, chat_service: ChatService) -> Observable[list[ChatMessage]]:
        return (await chat_service.get_chat_room(room_name)).messages


@command
class SendMessage(BaseModel):
    room_name: str
    user: str
    message: str

    # Publishes to the broker; the room updates when the message comes back from it.
    async def handle(self, publisher: ChatPublisher) -> None:
        await publisher.publish(
            ChatMessageEnvelope(
                room_name=self.room_name,
                id=ChatMessageId.new(),
                user=self.user,
                sent_at=datetime.now(UTC),
                message=self.message,
            )
        )
```
