import hashlib
import json
import time
from collections import OrderedDict
from collections.abc import Sequence

from app.clients.base import Conversation

Turn = tuple[str, str]  # (role, text)


class ConversationStore:
    """Maps a conversation's history to the live provider chat that produced it.

    OpenAI clients resend the whole history each request. After every reply the service
    stores `history + reply` -> Conversation. A later request whose earlier messages hash to
    that key continues the same chat and sends only its newest message.

    Each entry also remembers `conversation.version` at the time it was stored. If the chat
    has had more replies since (e.g. the client retried or edited an earlier message),
    the entry is stale and is not used.

    In-memory LRU with a TTL. Entries are lost on restart, and those requests then start a
    new chat with the full history.
    """

    def __init__(self, max_entries: int, ttl_seconds: float) -> None:
        self._max_entries = max_entries
        self._ttl = ttl_seconds
        self._entries: OrderedDict[str, tuple[Conversation, int, float]] = OrderedDict()

    def get(self, turns: Sequence[Turn]) -> Conversation | None:
        key = history_key(turns)
        entry = self._entries.get(key)
        if entry is None:
            return None
        conversation, version, expires_at = entry
        if time.monotonic() > expires_at or conversation.version != version:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return conversation

    def put(self, turns: Sequence[Turn], conversation: Conversation) -> None:
        key = history_key(turns)
        self._entries[key] = (conversation, conversation.version, time.monotonic() + self._ttl)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entries)


def history_key(turns: Sequence[Turn]) -> str:
    """Stable hash of a history; whitespace differences don't matter."""
    normalized = [[role, " ".join(text.split())] for role, text in turns]
    return hashlib.sha256(json.dumps(normalized).encode()).hexdigest()
