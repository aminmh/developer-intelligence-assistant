"""Lets a chat about one project read the projects linked to it.

The answer service puts the allowed projects in the run's context, each with one revision for the whole answer. This is
the only place that switches a tool call to another project, and it asks for that project's consent every time, because
consent may be withdrawn while an answer runs. Spec: @.archcore/linked-repositories/linked-repositories.spec.md
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from agent_tools.types import LinkedProject, ToolCallRejected, ToolContext, ToolDefinition

LINKED_TOOLS = frozenset({"code_text_search", "code_read", "code_outline", "code_symbol_lookup", "frontend_ui_map"})
_ROLES = {"provider": "the back end that {project} calls", "consumer": "a front end that calls {project}"}


def schema_for(definition: ToolDefinition, context: ToolContext) -> dict[str, Any]:
    """The tool's arguments, with ``project`` when this chat may read other projects."""
    if not context.linked_projects or definition.name not in LINKED_TOOLS:
        return definition.input_schema
    names = [context.project_id, *(linked.project_id for linked in context.linked_projects)]
    project = {"type": "string", "enum": names, "description": f"Which repository to read; default {context.project_id}."}
    return {**definition.input_schema, "properties": {**definition.input_schema.get("properties", {}), "project": project}}


def linked_context(context: ToolContext, project: Any) -> ToolContext:
    """The context to read ``project`` with. Raises when this answer may not read it."""
    if project == context.project_id:
        return context
    linked = next((item for item in context.linked_projects if item.project_id == project), None)
    if linked is None:
        raise ToolCallRejected("not_linked", "This answer cannot read that project. Leave out 'project' to read the current one.")
    from infra.remote_consent import remote_source_allowed

    if not remote_source_allowed(linked.project_id):
        raise ToolCallRejected("consent", f"{linked.project_id} does not allow sending its source to the external model.")
    return replace(context, project_id=linked.project_id, revision_id=linked.revision_id, commit_sha=None, workspace_path=None, filename="",
                   linked_projects=(), linked_left_out=())


def split_project(name: str, arguments: dict[str, Any], context: ToolContext) -> tuple[dict[str, Any], ToolContext]:
    """The call without ``project``, and the context of the project it names."""
    if name not in LINKED_TOOLS or "project" not in arguments:
        return arguments, context
    rest = {key: value for key, value in arguments.items() if key != "project"}
    return rest, linked_context(context, arguments["project"])


def guidance(context: ToolContext) -> str:
    """What the model must know about the other repositories; "" when there are none."""
    left_out = "".join(f"\n- {name} is linked too, but its source may not be sent to you. When the question needs it, say that you could not read it."
                       for name in context.linked_left_out)
    if not context.linked_projects:
        return f"\n\nLinked repositories:{left_out}" if left_out else ""
    lines = "".join(f"\n- {item.project_id}: {' and '.join(_ROLES[role].format(project=context.project_id) for role in item.roles)} ({item.version} code)."
                    for item in context.linked_projects)
    return (f"\n\nLinked repositories. The project of this chat is {context.project_id}. You can also read:{lines}{left_out}\n"
            "- Pass 'project' to a code tool to read one of them. Without it you read the project of this chat.\n"
            "- To follow a request from a screen into the back end, call api_handler. Take the method and path from the 'requests' that "
            "frontend_ui_map lists for the component, or from code you read; never guess them. To find who calls a route, call api_callers. "
            "Do not match the two sides by similar names: both repositories may have an `Order`.\n"
            f"- Cite a line of another repository with its real name in front, such as `{context.linked_projects[0].project_id}:src/file.ext:12`; "
            "tool results give it in 'cite'. Cite the project of this chat without a name, such as `src/file.ext:12`.\n"
            "- When api_callers fails or says it could not check, the callers are unknown. Then say neither that a route is used nor that it is unused.")
