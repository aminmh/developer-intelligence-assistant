"""Starts Chat: answers over a project's indexes, saved chats and approvals of tool calls."""
from __future__ import annotations


def start(host) -> None:
    from agent_tools.conversations import ConversationStore
    from rag.feedback_http import router as feedback_router
    from rag.http import router as chat_router
    from routers.chat_prompt import router as prompt_router
    from routers.code_tools import router as code_tools_router
    from routers.tool_approvals import router as approvals_router

    for router in (prompt_router, chat_router, feedback_router, code_tools_router, approvals_router):
        host.app.include_router(router)
    host.on_startup("Chat conversation cleanup", lambda: ConversationStore().prune())  # conversations idle for a month
