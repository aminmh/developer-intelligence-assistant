"""Chat across linked repositories: who may be read, and how. Spec: .archcore/linked-repositories/linked-repositories.spec.md"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

import agent_tools.approvals as approvals
import agent_tools.runtime as runtime
import rag.linked as rag_linked
from agent_tools.linked import guidance, linked_context, schema_for
from agent_tools.limits import ToolLimits
from agent_tools.registry import ToolRegistry
from agent_tools.types import EFFECT_READ_ONLY, EFFECT_SIDE_EFFECTING, USER_WORKFLOWS, LinkedProject, ToolCallRejected, ToolContext, ToolDefinition
from api_contracts.store import ContractStore
from tests.test_agent_runtime import _model

API = LinkedProject("api", ("provider",), "rev_api")
CONTEXT = ToolContext(workflow="chat", project_id="web", revision_id="rev_web", commit_sha="c" * 40, workspace_path="/uploads/web", linked_projects=(API,), linked_left_out=("hr",))


@pytest.fixture
def consents(monkeypatch):
    allowed = {"web", "api"}
    monkeypatch.setattr("infra.remote_consent.remote_source_allowed", lambda project_id: project_id in allowed)
    return allowed


@pytest.fixture(autouse=True)
def quiet(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RUNS_DIR", str(tmp_path))
    monkeypatch.setattr(approvals, "_checkpoint_conn", None)
    monkeypatch.setattr(runtime, "_overview_for", lambda _context: "")
    yield
    if approvals._checkpoint_conn is not None:
        approvals._checkpoint_conn.close()


def tool(name, seen, effect=EFFECT_READ_ONLY, **more):
    schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}
    return ToolDefinition(name=name, description=name, input_schema=schema, effect=effect, source="builtin", workflows=USER_WORKFLOWS,
                          handler=lambda args, context: seen.append((args, context)) or {"content": "x"}, **more)


def calls(*items):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{number}", "type": "tool_call"} for number, (name, args) in enumerate(items)])


def run(context, tools, *messages):
    registry = ToolRegistry(builtins=tools, managed_loader=lambda: [])
    return list(runtime.stream_agent_answer("Q", "system", context, registry=registry, limits=ToolLimits(), model=_model(*messages)))


def test_a_code_tool_reads_the_linked_project_at_its_revision(consents):
    seen = []
    run(CONTEXT, [tool("code_read", seen)], calls(("code_read", {"path": "a.php", "project": "api"}), ("code_read", {"path": "b.ts"}), ("code_read", {"path": "c.ts", "project": "web"})),
        AIMessage(content="done"))
    read = {args["path"]: context for args, context in seen}
    assert (read["a.php"].project_id, read["a.php"].revision_id, read["a.php"].commit_sha, read["a.php"].workspace_path) == ("api", "rev_api", None, None)
    assert read["b.ts"] == read["c.ts"] == CONTEXT
    assert all("project" not in args for args, _context in seen)


def test_an_unlinked_project_and_a_withdrawn_consent_are_refused_before_anything_is_read(consents):
    seen = []
    def refused(project):
        done = run(CONTEXT, [tool("code_read", seen)], calls(("code_read", {"path": "a", "project": project})), AIMessage(content="done"))[-1]
        return done["tool_calls"][0]["error"]
    assert (refused("payroll"), refused("hr")) == ("not_linked", "not_linked")
    consents.discard("api")
    assert refused("api") == "consent" and seen == []


def test_the_project_argument_is_offered_only_with_links_and_only_for_reading():
    seen = []
    assert schema_for(tool("code_read", seen), CONTEXT)["properties"]["project"]["enum"] == ["web", "api"]
    alone = ToolContext(workflow="chat", project_id="web")
    for definition, context in ((tool("code_read", seen), alone), (tool("create_ticket", seen), CONTEXT)):
        assert schema_for(definition, context) is definition.input_schema
    assert guidance(alone) == ""
    text = guidance(CONTEXT)
    assert "api: the back end that web calls (newest code)" in text and "`api:src/file.ext:12`" in text and "hr is linked too, but its source may not be sent" in text


def test_tools_about_links_are_offered_only_with_links(consents):
    offered = []

    class Watched(type(_model())):
        def bind_tools(self, tools, **_options):
            offered.append({item.name: sorted((item.args_schema.get("properties") or {})) for item in tools})
            return self

    tools = [tool("api_handler", [], needs_links=True), tool("code_read", [])]
    registry = ToolRegistry(builtins=tools, managed_loader=lambda: [])
    for context in (CONTEXT, ToolContext(workflow="chat", project_id="web")):
        list(runtime.stream_agent_answer("Q", "system", context, registry=registry, limits=ToolLimits(), model=Watched(responses=[AIMessage(content="done")])))
    assert offered == [{"api_handler": ["path"], "code_read": ["path", "project"]}, {"code_read": ["path"]}]


def test_a_paused_answer_continues_without_the_linked_projects(consents):
    """Access may be taken away while it waits for a decision."""
    seen = []
    tools = [tool("create_ticket", seen, EFFECT_SIDE_EFFECTING), tool("code_read", seen)]
    paused = run(CONTEXT, tools, calls(("create_ticket", {"path": "t"})))[-1]
    assert paused["type"] == "agent_paused"
    approval = approvals.ApprovalStore().get(paused["approval_id"])
    assert (list(approval.run["context"]["linked_projects"]), list(approval.run["context"]["linked_left_out"])) == ([], [])
    approval = SimpleNamespace(**{**approval.__dict__, "status": "approved"})
    done = list(runtime.resume_agent_answer(approval, registry=ToolRegistry(builtins=tools, managed_loader=lambda: []), limits=ToolLimits(),
                                            model=_model(calls(("code_read", {"path": "a.php", "project": "api"})), AIMessage(content="done"))))[-1]
    assert done["tool_calls"][-1]["error"] == "not_linked"
    assert [args["path"] for args, _context in seen] == ["t"]


# ── which projects an answer may read ────────────────────────────────────────

@pytest.fixture
def linked(tmp_path, monkeypatch, consents):
    store = ContractStore(tmp_path / "contracts")
    for other in ("api", "hr", "empty"):
        store.link("web", other)
    monkeypatch.setattr("api_contracts.store.default_store", lambda: store)
    monkeypatch.setattr("modules.registry.why_off", lambda _module: None)
    consents.add("empty")
    newest = {"revision_id": "rev_new", "commit_sha": "n" * 40}
    known = {"api": {"live": {"revision_id": "rev_live", "commit_sha": "l" * 40}, "live_unknown": None, "newest": newest},
             "empty": {"live": None, "live_unknown": "No live branch.", "newest": None}}
    monkeypatch.setattr("projects.linked_versions.versions", lambda name: known[name])
    return known


def test_only_real_partners_the_server_named_and_that_allow_it_are_read(linked):
    body = {"project_id": "web", "query": "q", "linked_projects": ["api", "hr", "empty", "payroll"]}
    found = rag_linked.with_linked_projects(body, trusted=True)
    assert [(row["project_id"], row["roles"], row["revision_id"], row["version"]) for row in found[rag_linked.RESOLVED]] == [("api", ["provider"], "rev_new", "newest")]
    assert [row["project_id"] for row in found[rag_linked.LEFT_OUT]] == ["empty", "hr"]
    assert "payroll" not in json.dumps(found) and "linked_projects" not in found
    context = runtime.tool_context(found, "chat")
    assert (context.linked_projects, context.linked_left_out) == ((LinkedProject("api", ("provider",), "rev_new"),), ("empty", "hr"))


def test_a_client_cannot_name_linked_projects_itself(linked):
    forged = {"project_id": "web", "linked_projects": ["api"], rag_linked.RESOLVED: [{"project_id": "payroll", "roles": [], "revision_id": "r", "version": "newest"}]}
    assert rag_linked.with_linked_projects(forged, trusted=False) == {"project_id": "web"}
    assert [row["project_id"] for row in rag_linked.with_linked_projects(forged, trusted=True)[rag_linked.RESOLVED]] == ["api"]
    assert rag_linked.with_linked_projects({**forged, "use_remote": False}, trusted=True) == {"project_id": "web", "use_remote": False}


def test_the_live_version_is_read_when_asked_and_never_faked(linked):
    ask = lambda: rag_linked.with_linked_projects({"project_id": "web", "linked_projects": ["api"], "linked_version": "live"}, trusted=True)[rag_linked.RESOLVED][0]
    assert (ask()["revision_id"], ask()["version"], "note" in ask()) == ("rev_live", "live", False)
    linked["api"].update(live=None, live_unknown="No live branch.")
    assert (ask()["revision_id"], ask()["version"]) == ("rev_new", "newest") and "live version is unknown" in ask()["note"]


# ── following a request ──────────────────────────────────────────────────────

def test_the_two_api_tools_stay_inside_the_allowed_projects(tmp_path, monkeypatch, consents):
    import agent_tools.linked_api as tools

    (tmp_path / "routes.php").write_text("<?php\nfunction show() {\n  return 'sk-live';\n}\n")
    route = {"method": "GET", "path": "/orders/{id}", "handler": "show", "file": "routes.php", "line": 2, "declared": "routes.php:9", "symbols": [], "span": [2, 4], "found_by": "ai"}
    code = SimpleNamespace(routes=lambda _project, _revision: {"routes": [route]}, revision=lambda _project, _revision: {}, source=lambda *_: SimpleNamespace(path=tmp_path),
                           ui_maps=lambda _project, _revision: {"maps": [{"http_calls": [{"method": "GET", "url": "/x/songs"}]}]})
    monkeypatch.setattr("projects.frontend.linked_code.LinkedCode", lambda: code)
    [row] = tools._handler({"method": "GET", "path": "/api/orders/{orderId}"}, CONTEXT)["back_ends"]
    assert (row["project"], row["handlers"][0]["line"], row["handlers"][0]["found_by"]) == ("api", 2, "AI, not a parser")
    assert row["handlers"][0]["cite"] == "api:routes.php:2"
    assert "function show()" in row["handlers"][0]["source"]
    assert "None of its 1 routes" in tools._handler({"method": "POST", "path": "/x"}, CONTEXT)["back_ends"][0]["note"]

    asked = []
    monkeypatch.setattr("projects.frontend.callers.callers_of_routes", lambda project, _routes, *, only: asked.append((project, only)) or {"front_ends": [
        {"project_id": "web", "checked": True, "reason": None, "live_unknown": "No live branch.", "unresolved_requests": 6, "callers": found, "callers_total": len(found)}]})
    found = [{"route": "GET /orders", "when": "now", "files": [{"file": "src/a.ts", "line": 4}]}]
    [end] = tools._callers({"method": "GET", "path": "/orders"}, CONTEXT)["front_ends"]
    assert end["callers"][0]["files"] == [{"cite": "src/a.ts:4"}] and "note" not in end
    back_end = ToolContext(workflow="chat", project_id="api", linked_projects=(LinkedProject("web", ("consumer",), "r"),))
    [end] = tools._callers({"method": "GET", "path": "/orders"}, back_end)["front_ends"]
    assert end["callers"][0]["files"] == [{"cite": "web:src/a.ts:4"}]         # a linked file is named only with its project
    found = []
    [end] = tools._callers({"method": "GET", "path": "/orders"}, back_end)["front_ends"]
    assert "live version is unknown" in end["note"] and "No caller was found" not in end["note"]
    assert "6 requests" in end["note"] and "not evidence that it is used" in end["note"]
    asked.pop()
    assert asked == [("api", {"web"}), ("api", {"web"})]
    consents.discard("web")
    with pytest.raises(ToolCallRejected):
        tools._callers({"method": "GET", "path": "/orders"}, back_end)
    consents.discard("api")
    assert "does not allow" in tools._handler({"method": "GET", "path": "/orders/1"}, CONTEXT)["back_ends"][0]["could_not_check"]
    for handler in (tools._handler, tools._callers):
        with pytest.raises(ToolCallRejected, match="linked"):
            handler({"method": "GET", "path": "/x"}, ToolContext(workflow="chat", project_id="web"))
    with pytest.raises(ToolCallRejected):
        linked_context(CONTEXT, "payroll")


def test_api_tools_with_an_unknown_method_and_with_partly_read_code(monkeypatch, consents):
    import agent_tools.linked_api as linked_api

    route = {"method": "POST", "path": "/api/orders", "handler": "Orders::store", "file": "o.php", "line": 3, "declared": "", "symbols": [], "span": None, "found_by": "parser"}
    code = SimpleNamespace(routes=lambda *_args: {"routes": [route]}, revision=lambda *_args: {}, source=lambda *_args: SimpleNamespace(path="/none"))
    monkeypatch.setattr("projects.frontend.linked_code.LinkedCode", lambda: code)
    monkeypatch.setattr("projects.frontend.handlers.handler_source", lambda *_args: {})
    [row] = linked_api._handler({"method": "ANY", "path": "/api/orders"}, CONTEXT)["back_ends"]
    assert [(item["handler"], item["possible"]) for item in row["handlers"]] == [("Orders::store", True)] and "note" not in row

    end = {"project_id": "web", "checked": True, "reason": None, "incomplete": "Its code was read only in part: x", "live_unknown": None, "callers": []}
    monkeypatch.setattr("projects.frontend.callers.callers_of_routes", lambda *_args, **_options: {"front_ends": [end]})
    [found] = linked_api._callers({"method": "POST", "path": "/api/orders"}, CONTEXT)["front_ends"]
    assert found["could_not_check"] == end["incomplete"] and "note" not in found
