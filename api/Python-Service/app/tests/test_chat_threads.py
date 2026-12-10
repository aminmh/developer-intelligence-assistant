"""Saved chats: the history list with archive, remove and per-user isolation."""
from __future__ import annotations

import pytest

from agent_tools.conversations import ConversationStore

CID = "conv-00000001"


@pytest.fixture()
def store(tmp_path):
    return ConversationStore(tmp_path / "chats.sqlite")


def _messages(text="how does charge work?"):
    return [{"id": "u1", "role": "user", "content": text, "timestamp": "10:00"},
            {"id": "a1", "role": "assistant", "content": "It bills.", "timestamp": "10:00", "streaming": True}]


def test_save_list_and_read_back(store):
    saved = store.save_thread("alice", CID, _messages())
    assert saved["title"] == "how does charge work?" and saved["message_count"] == 2
    assert [t["id"] for t in store.list_threads("alice")] == [CID]
    thread = store.get_thread("alice", CID)
    assert thread["messages"][1]["streaming"] is False


def test_threads_belong_to_their_owner(store):
    store.save_thread("alice", CID, _messages())
    assert store.list_threads("bob") == [] and store.get_thread("bob", CID) is None
    assert store.delete_thread("bob", CID) is False and store.set_archived("bob", CID, True) is False


def test_archive_restore_and_resave_keeps_state(store):
    store.save_thread("alice", CID, _messages())
    assert store.set_archived("alice", CID, True)
    assert store.list_threads("alice") == [] and [t["id"] for t in store.list_threads("alice", archived=True)] == [CID]
    store.save_thread("alice", CID, _messages() + [{"id": "u2", "role": "user", "content": "more", "timestamp": "10:01"}])
    assert store.list_threads("alice", archived=True)[0]["message_count"] == 3
    store.set_archived("alice", CID, False)
    assert [t["id"] for t in store.list_threads("alice")] == [CID]


def test_delete_removes_transcript_and_follow_up_memory(store):
    store.save_thread("alice", CID, _messages())
    store.add("alice", CID, "q", "a")
    assert store.delete_thread("alice", CID)
    assert store.get_thread("alice", CID) is None and store.history("alice", CID) == []


def test_typed_secrets_are_redacted_and_empty_chats_are_not_saved(store):
    store.save_thread("alice", CID, _messages("my key is sk-abcdefghijklmnopqrstuvwxyz123456"))
    assert "sk-abcdefghij" not in store.get_thread("alice", CID)["messages"][0]["content"]
    assert store.save_thread("alice", "conv-00000002", [{"id": "a", "role": "assistant", "content": "hi"}]) is None
    assert store.save_thread("alice", "bad id", _messages()) is None


def test_prune_leaves_saved_chats(store):
    store.save_thread("alice", CID, _messages())
    store.prune()
    assert store.get_thread("alice", CID) is not None
