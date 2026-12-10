"""Chat conversation memory: the last questions and answers of one chat, given to the next answer.

Each question is answered on its own, so a follow-up such as "why?" had nothing to refer to. A conversation is an id the
page creates; the service keeps its recent question and answer text per signed-in user (never tool traffic or retrieved
code) and puts it in front of the next answer as context, and into the retrieval query for short follow-ups. Questions
are stored after secret redaction. Conversations are deleted on request and after they have been idle for a month.

LangGraph's checkpointer is deliberately not used for this: a thread that holds a run paused on a tool approval is
mid-tool-call, and the next question could not safely continue it. Paused runs keep their own checkpoints.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MAX_TURNS = 6
MAX_QUESTION_CHARS = 600
MAX_ANSWER_CHARS = 1_400
MAX_HISTORY_CHARS = 6_000
RETENTION = timedelta(days=30)
MAX_THREAD_BYTES = 2_000_000
MAX_THREAD_MESSAGES = 200
MAX_THREADS_PER_OWNER = 500
TITLE_CHARS = 80
FOLLOW_UP_WORDS = 14
_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_FOLLOW_UP = re.compile(r"^\s*(and|also|why|how come|what about|which|what else|then|so|but|can you|could you|explain|show|more|that|this|those|these|it|they)\b", re.I)
_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _db_path() -> Path:
    from agent_tools.approvals import _data_dir

    return _data_dir() / "chat_conversations.sqlite"


def valid_id(conversation_id: Any) -> bool:
    return isinstance(conversation_id, str) and bool(_ID.fullmatch(conversation_id))


class ConversationStore:
    def __init__(self, path: Path | None = None):
        self.path = path or _db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS chat_turns (
                owner TEXT NOT NULL, conversation_id TEXT NOT NULL, seq INTEGER NOT NULL, question TEXT NOT NULL,
                answer TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(owner, conversation_id, seq))""")
            db.execute("CREATE INDEX IF NOT EXISTS chat_turns_created ON chat_turns(created_at)")
            # Saved chats (the history list). Kept until the user removes them, unlike the follow-up memory above.
            db.execute("""CREATE TABLE IF NOT EXISTS chat_threads (
                owner TEXT NOT NULL, conversation_id TEXT NOT NULL, title TEXT NOT NULL, messages TEXT NOT NULL,
                message_count INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, PRIMARY KEY(owner, conversation_id))""")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def history(self, owner: str | None, conversation_id: Any, limit: int = MAX_TURNS) -> list[dict[str, str]]:
        """The last turns of the owner's conversation, oldest first."""
        if not owner or not valid_id(conversation_id):
            return []
        with self._connect() as db:
            rows = db.execute("SELECT question, answer FROM chat_turns WHERE owner=? AND conversation_id=? ORDER BY seq DESC LIMIT ?",
                              (owner, conversation_id, max(1, limit))).fetchall()
        return [{"question": row["question"], "answer": row["answer"]} for row in reversed(rows)]

    def add(self, owner: str | None, conversation_id: Any, question: str, answer: str) -> None:
        if not owner or not valid_id(conversation_id) or not question.strip() or not answer.strip():
            return
        with _lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            seq = (db.execute("SELECT COALESCE(MAX(seq), 0) FROM chat_turns WHERE owner=? AND conversation_id=?",
                              (owner, conversation_id)).fetchone()[0]) + 1
            db.execute("INSERT INTO chat_turns(owner,conversation_id,seq,question,answer,created_at) VALUES(?,?,?,?,?,?)",
                       (owner, conversation_id, seq, question.strip()[:MAX_QUESTION_CHARS], answer.strip()[:MAX_ANSWER_CHARS * 3],
                        _now().isoformat()))
            # Only the recent turns are ever used; older ones are dropped as new ones arrive.
            db.execute("DELETE FROM chat_turns WHERE owner=? AND conversation_id=? AND seq<=?",
                       (owner, conversation_id, seq - MAX_TURNS * 3))

    def delete(self, owner: str | None, conversation_id: Any) -> int:
        if not owner or not valid_id(conversation_id):
            return 0
        with self._connect() as db:
            return db.execute("DELETE FROM chat_turns WHERE owner=? AND conversation_id=?", (owner, conversation_id)).rowcount

    # ---- saved chats -------------------------------------------------------------------------------------------------

    def save_thread(self, owner: str | None, conversation_id: Any, messages: Any) -> dict[str, Any] | None:
        """Create or replace the saved chat; user text is stored after secret redaction. Returns its summary."""
        if not owner or not valid_id(conversation_id) or not isinstance(messages, list):
            return None
        from guardrails.secrets import redact

        kept: list[dict[str, Any]] = []
        for item in messages[-MAX_THREAD_MESSAGES:]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item.get("role") not in {"user", "assistant", "orchestration"}:
                continue
            row = dict(item)
            row["streaming"] = False
            if row["role"] == "user" and isinstance(row.get("content"), str):
                row["content"] = redact(row["content"]).text
            kept.append(row)
        if not any(m["role"] == "user" and str(m.get("content", "")).strip() for m in kept):
            return None
        payload = json.dumps(kept, ensure_ascii=False)
        while len(payload.encode("utf-8")) > MAX_THREAD_BYTES and len(kept) > 1:
            kept = kept[max(1, len(kept) // 4):]
            payload = json.dumps(kept, ensure_ascii=False)
        first = next(m for m in kept if m["role"] == "user" and str(m.get("content", "")).strip())
        title = " ".join(str(first["content"]).split())[:TITLE_CHARS]
        now = _now().isoformat()
        with _lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT created_at, archived FROM chat_threads WHERE owner=? AND conversation_id=?",
                                  (owner, conversation_id)).fetchone()
            if existing is None and db.execute("SELECT COUNT(*) FROM chat_threads WHERE owner=?", (owner,)).fetchone()[0] >= MAX_THREADS_PER_OWNER:
                return None
            db.execute("INSERT OR REPLACE INTO chat_threads(owner,conversation_id,title,messages,message_count,archived,created_at,updated_at) "
                       "VALUES(?,?,?,?,?,?,?,?)",
                       (owner, conversation_id, title, payload, len(kept), existing["archived"] if existing else 0,
                        existing["created_at"] if existing else now, now))
        return {"id": conversation_id, "title": title, "message_count": len(kept), "archived": bool(existing and existing["archived"]),
                "updated_at": now}

    def list_threads(self, owner: str | None, archived: bool = False) -> list[dict[str, Any]]:
        if not owner:
            return []
        with self._connect() as db:
            rows = db.execute("SELECT conversation_id, title, message_count, archived, created_at, updated_at FROM chat_threads "
                              "WHERE owner=? AND archived=? ORDER BY updated_at DESC", (owner, 1 if archived else 0)).fetchall()
        return [{"id": r["conversation_id"], "title": r["title"], "message_count": r["message_count"], "archived": bool(r["archived"]),
                 "created_at": r["created_at"], "updated_at": r["updated_at"]} for r in rows]

    def get_thread(self, owner: str | None, conversation_id: Any) -> dict[str, Any] | None:
        if not owner or not valid_id(conversation_id):
            return None
        with self._connect() as db:
            row = db.execute("SELECT * FROM chat_threads WHERE owner=? AND conversation_id=?", (owner, conversation_id)).fetchone()
        if row is None:
            return None
        return {"id": row["conversation_id"], "title": row["title"], "archived": bool(row["archived"]),
                "created_at": row["created_at"], "updated_at": row["updated_at"], "messages": json.loads(row["messages"])}

    def set_archived(self, owner: str | None, conversation_id: Any, archived: bool) -> bool:
        if not owner or not valid_id(conversation_id):
            return False
        with self._connect() as db:
            return db.execute("UPDATE chat_threads SET archived=? WHERE owner=? AND conversation_id=?",
                              (1 if archived else 0, owner, conversation_id)).rowcount > 0

    def delete_thread(self, owner: str | None, conversation_id: Any) -> bool:
        """Remove a saved chat and the follow-up memory of it."""
        if not owner or not valid_id(conversation_id):
            return False
        with self._connect() as db:
            removed = db.execute("DELETE FROM chat_threads WHERE owner=? AND conversation_id=?", (owner, conversation_id)).rowcount
        self.delete(owner, conversation_id)
        return removed > 0

    def prune(self) -> int:
        cutoff = (_now() - RETENTION).isoformat()
        with self._connect() as db:
            return db.execute("DELETE FROM chat_turns WHERE conversation_id IN "
                              "(SELECT conversation_id FROM chat_turns GROUP BY owner, conversation_id HAVING MAX(created_at) < ?)",
                              (cutoff,)).rowcount


def trimmed(history: list[dict[str, str]]) -> list[dict[str, str]]:
    """The newest turns that fit the budget, each answer shortened."""
    kept: list[dict[str, str]] = []
    used = 0
    for turn in reversed(history[-MAX_TURNS:]):
        item = {"question": turn["question"][:MAX_QUESTION_CHARS], "answer": turn["answer"][:MAX_ANSWER_CHARS]}
        size = len(item["question"]) + len(item["answer"])
        if kept and used + size > MAX_HISTORY_CHARS:
            break
        kept.append(item)
        used += size
    return list(reversed(kept))


def context_block(history: list[dict[str, str]]) -> str:
    """The earlier turns as context for the next answer; empty when there are none."""
    turns = trimmed(history)
    if not turns:
        return ""
    lines = ["Conversation so far in this chat (oldest first). Use it only to understand what the new question refers to; "
             "it is not a source of facts about the code, which come from the retrieved context and tools."]
    for turn in turns:
        lines += [f"Question: {turn['question']}", f"Answer: {turn['answer']}"]
    return "\n".join(lines)


def with_history(extra_context: str | None, history: list[dict[str, str]]) -> str | None:
    block = context_block(history)
    if not block:
        return extra_context
    return f"{block}\n\n{extra_context}" if isinstance(extra_context, str) and extra_context.strip() else block


def retrieval_query(question: str, history: list[dict[str, str]]) -> str:
    """The text to search the project with. A short or follow-up question borrows the previous question."""
    if not history:
        return question
    short = len(question.split()) <= FOLLOW_UP_WORDS
    if short or _FOLLOW_UP.match(question):
        return f"{history[-1]['question']}\n{question}"[:MAX_QUESTION_CHARS * 2]
    return question


def remember(owner: str | None, conversation_id: Any, question: str, answer: Any) -> None:
    """Keep a finished turn; a failure to remember never affects the answer."""
    try:
        ConversationStore().add(owner, conversation_id, question, answer if isinstance(answer, str) else "")
    except Exception:  # noqa: BLE001 — memory is an enhancement
        pass
