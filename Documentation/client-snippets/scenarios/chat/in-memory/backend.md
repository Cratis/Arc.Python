```python
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from cratis_arc import Observable, ObservableSubject, command, concept, query, read_model
from pydantic import BaseModel


# chat/chat_room.py
class ChatRoom:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: list[ChatMessage] = []
        # Holds the room's full history and hands it to every new subscriber.
        self.messages: ObservableSubject[list[ChatMessage]] = ObservableSubject([])

    def send(self, user: str, message: str) -> None:
        with self._lock:
            self._history.append(
                ChatMessage(id=ChatMessageId.new(), user=user, sent_at=datetime.now(UTC), message=message)
            )
            self.messages.next(list(self._history))


# Register as a singleton: arc.services.add_singleton(ChatService)
class ChatService:
    def __init__(self) -> None:
        self._rooms: dict[str, ChatRoom] = {}
        self._lock = threading.Lock()

    def get_chat_room(self, name: str) -> ChatRoom:
        with self._lock:
            return self._rooms.setdefault(name, ChatRoom())


# chat/chat_room_page.py
@concept
@dataclass(frozen=True)
class ChatMessageId:
    value: UUID

    @staticmethod
    def new() -> ChatMessageId:
        return ChatMessageId(uuid4())


@read_model
class ChatMessage(BaseModel):
    id: ChatMessageId
    user: str
    sent_at: datetime
    message: str

    # Every subscriber gets the room's current history, then each new one. The subject keeps one queue
    # per subscriber and drops it when the client leaves, so there is no relay to dispose of.
    @query
    def for_room(room_name: str, chat_service: ChatService) -> Observable[list[ChatMessage]]:
        return chat_service.get_chat_room(room_name).messages


@command
class SendMessage(BaseModel):
    room_name: str
    user: str
    message: str

    def handle(self, chat_service: ChatService) -> None:
        chat_service.get_chat_room(self.room_name).send(self.user, self.message)
```
