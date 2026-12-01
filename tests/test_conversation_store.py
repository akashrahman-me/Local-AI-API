import time

from app.clients.base import Conversation
from app.services.conversation_store import ConversationStore, history_key


def test_get_put_roundtrip_ignoring_whitespace():
    store = ConversationStore(max_entries=10, ttl_seconds=60)
    conv = Conversation(ref="r1")
    store.put([("user", "hi  there\n"), ("assistant", "yo")], conv)
    assert store.get([("user", "hi there"), ("assistant", "yo")]) is conv
    assert store.get([("user", "hi there"), ("assistant", "different")]) is None


def test_stale_entry_is_not_used_after_conversation_moves_on():
    store = ConversationStore(max_entries=10, ttl_seconds=60)
    conv = Conversation(ref="r1", version=1)
    store.put([("user", "q1"), ("assistant", "a1")], conv)
    conv.version = 2  # the chat got another reply since
    assert store.get([("user", "q1"), ("assistant", "a1")]) is None


def test_ttl_and_lru_eviction(monkeypatch):
    store = ConversationStore(max_entries=2, ttl_seconds=60)
    for i in range(3):
        store.put([("user", str(i))], Conversation(ref=str(i)))
    assert len(store) == 2
    assert store.get([("user", "0")]) is None

    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + 61)
    assert store.get([("user", "2")]) is None


def test_history_key_depends_on_roles():
    assert history_key([("user", "x")]) != history_key([("assistant", "x")])
