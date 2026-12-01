"""Chat memory: a follow-up question is answered with the earlier turns of the same conversation."""
from __future__ import annotations

import json
import sys
import types

import pytest

from agent_tools import conversations
from agent_tools.conversations import ConversationStore
from rag.answer_service import AnswerService

CID = "conv_aaaaaaaa1111"


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "chat.sqlite"
    monkeypatch.setattr(conversations, "_db_path", lambda: path)
    return ConversationStore(path)


def test_turns_are_kept_per_owner_and_conversation_oldest_first(store):
    store.add("alice", CID, "What is Order?", "A Doctrine entity.")
    store.add("alice", CID, "Who writes it?", "OrderService.")
    store.add("bob", CID, "Secret question", "Secret answer")
    store.add("alice", "conv_bbbbbbbb2222", "Other chat", "Other")

    assert [t["question"] for t in store.history("alice", CID)] == ["What is Order?", "Who writes it?"]
    assert store.history("bob", CID)[0]["answer"] == "Secret answer"      # never mixed with alice's
    assert store.history(None, CID) == [] and store.history("alice", "bad id!") == []


def test_only_the_recent_turns_are_kept_and_a_conversation_can_be_forgotten(store):
    for index in range(conversations.MAX_TURNS * 3 + 5):
        store.add("alice", CID, f"q{index}", f"a{index}")

    history = store.history("alice", CID, limit=100)
    assert len(history) == conversations.MAX_TURNS * 3 and history[-1]["question"] == f"q{conversations.MAX_TURNS * 3 + 4}"
    assert store.delete("alice", CID) == len(history)
    assert store.history("alice", CID) == []


def test_old_conversations_are_pruned(store):
    store.add("alice", CID, "old", "old")
    with store._connect() as db:
        db.execute("UPDATE chat_turns SET created_at='2000-01-01T00:00:00+00:00'")
    store.add("alice", "conv_bbbbbbbb2222", "fresh", "fresh")

    assert store.prune() == 1
    assert store.history("alice", CID) == [] and store.history("alice", "conv_bbbbbbbb2222")


def test_the_context_block_is_bounded_and_marked_as_not_a_source_of_facts():
    history = [{"question": f"q{i}", "answer": "x" * 5_000} for i in range(10)]

    block = conversations.context_block(history)

    assert "not a source of facts about the code" in block
    assert len(block) < conversations.MAX_HISTORY_CHARS + 1_000 and "q9" in block and "q0" not in block
    assert conversations.context_block([]) == ""


def test_a_short_or_follow_up_question_borrows_the_previous_question_for_retrieval():
    history = [{"question": "How does the booking flow create invoices?", "answer": "In InvoiceService."}]

    assert "booking flow" in conversations.retrieval_query("why?", history)
    long_new_topic = "Where does the authentication middleware validate the JWT signature for tenant administrators across every module of the application"
    assert conversations.retrieval_query(long_new_topic, history) == long_new_topic
    assert conversations.retrieval_query("why?", []) == "why?"


def _service(seen):
    def answer_context(body, query, trace):
        seen["retrieval"] = query
        return [], [], "base context"

    return AnswerService(
        answer_context=answer_context, resolve_profile=lambda body, query: None, inspect_context=lambda results, body: None,
        domain_context=lambda results, body: None, resolve_preview_mode=lambda body: "off", report_stream_error=lambda exc: None)


def test_a_streamed_answer_sees_the_earlier_turns_and_is_remembered(store, monkeypatch):
    seen = {}
    module = types.ModuleType("rag.answer")

    def stream(question, **kwargs):
        seen["extra_context"] = kwargs["extra_context"]
        yield {"type": "done", "answer": f"Answer to {question}"}

    module.generate_answer_stream = stream
    monkeypatch.setitem(sys.modules, "rag.answer", module)
    service = _service(seen)

    list(service.stream({"query": "What does InvoiceService do?", "conversation_id": CID}, owner="alice"))
    assert "Conversation so far" not in (seen["extra_context"] or "")          # the first question has no history

    events = list(service.stream({"query": "why?", "conversation_id": CID}, owner="alice"))

    assert "Question: What does InvoiceService do?" in seen["extra_context"] and "base context" in seen["extra_context"]
    assert "InvoiceService" in seen["retrieval"]                               # the follow-up borrowed the previous question
    assert json.loads(events[-1][len("data: "):])["answer"] == "Answer to why?"
    assert [t["question"] for t in store.history("alice", CID)] == ["What does InvoiceService do?", "why?"]


def test_without_a_conversation_id_or_a_user_nothing_is_remembered(store, monkeypatch):
    module = types.ModuleType("rag.answer")
    module.generate_answer_stream = lambda question, **kwargs: iter([{"type": "done", "answer": "ok"}])
    monkeypatch.setitem(sys.modules, "rag.answer", module)
    service = _service({})

    list(service.stream({"query": "q1"}, owner="alice"))
    list(service.stream({"query": "q2", "conversation_id": CID}, owner=None))
    list(service.stream({"query": "q3", "conversation_id": "short"}, owner="alice"))

    assert store.history("alice", CID) == [] and store.history("alice", "short") == []


def test_a_gate_preview_and_a_paused_run_are_not_remembered(store, monkeypatch):
    module = types.ModuleType("rag.answer")
    module.generate_answer_stream = lambda question, **kwargs: iter([{"type": "done", "answer": "waiting", "paused": True}])
    monkeypatch.setitem(sys.modules, "rag.answer", module)

    list(_service({}).stream({"query": "delete the thing", "conversation_id": CID}, owner="alice"))

    assert store.history("alice", CID) == []
