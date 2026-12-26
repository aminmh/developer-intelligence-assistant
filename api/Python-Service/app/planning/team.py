"""The team of a project: the people Jira assigns work to, once an operator says they belong
(.archcore/planning/planning.spec.md clauses 17-22).

A person is linked to a DIA account by an operator, or by an e-mail address that the sign-in provider has verified. An
address that someone typed themselves never links: it would show them another person's figures.
"""
from __future__ import annotations

import json
import re
from typing import Any

from planning.store import PlanningStore, insert, new_id, now_iso

MEMBER, SUGGESTED, LEFT_OUT = "member", "suggested", "left_out"
MIN_AREA_ISSUES = 2


def meet(store: PlanningStore, project_id: str, people: dict[str, dict[str, Any]]) -> None:
    """Add the assignees Jira named, and take over a changed name or address. An operator's choices stay."""
    with store.connect() as db:
        known = {row["jira_name"] for row in db.execute("SELECT jira_name FROM planning_people WHERE project_id=?", (project_id,))}
        for name, found in people.items():
            if name in known:
                db.execute("UPDATE planning_people SET jira_key=?, display=?, email=? WHERE project_id=? AND jira_name=?",
                           (found["jira_key"], found["display"], found["email"], project_id, name))
            else:
                insert(db, "planning_people", {"person_id": new_id("ppl"), "project_id": project_id, "jira_name": name, **found, "updated_at": now_iso()})


def members(store: PlanningStore, project_id: str) -> list[dict[str, Any]]:
    return [row for row in store.rows("planning_people", project_id, "display, person_id") if row["status"] == MEMBER]


def person_of(store: PlanningStore, project_id: str, subject: str, verified_email: str | None) -> dict[str, Any] | None:
    """The one member this account belongs to. Two people with the same address match nobody."""
    people = members(store, project_id)
    linked = [row for row in people if row["subject"] == subject]
    if not linked and verified_email:
        linked = [row for row in people if not row["subject"] and row["email"] and row["email"] == verified_email.strip().lower()]
    if len(linked) != 1:
        return None
    if not linked[0]["subject"]:  # kept, so that the editor plugins know the person without an address
        with store.connect() as db:
            db.execute("UPDATE planning_people SET subject=?, claim_subject=NULL, claim_label=NULL WHERE person_id=? AND subject IS NULL", (subject, linked[0]["person_id"]))
    return linked[0]


def claim(store: PlanningStore, project_id: str, person_id: str, *, subject: str, label: str) -> None:
    """A member says who they are in Jira. An operator has to confirm it before it counts."""
    with store.connect() as db:
        db.execute("UPDATE planning_people SET claim_subject=NULL, claim_label=NULL WHERE project_id=? AND claim_subject=?", (project_id, subject))
        if not db.execute("UPDATE planning_people SET claim_subject=?, claim_label=? WHERE project_id=? AND person_id=? AND status=? AND subject IS NULL",
                          (subject, label[:200], project_id, person_id, MEMBER)).rowcount:
            raise KeyError(person_id)


def change(store: PlanningStore, project_id: str, person_id: str, wanted: dict[str, Any], *, actor: str) -> None:
    """``link``: "confirm" takes the claim, "remove" drops the claim and the account."""
    link = wanted.pop("link", None)
    if link == "confirm":
        row = next((row for row in store.rows("planning_people", project_id) if row["person_id"] == person_id), None)
        if row is None:
            raise KeyError(person_id)
        if not row["claim_subject"]:
            raise ValueError("Nobody asked to be linked to this person. Reload the page.")
        if any(other["subject"] == row["claim_subject"] and other["person_id"] != person_id for other in store.rows("planning_people", project_id)):
            raise ValueError("This account is linked to someone else already. Remove that link first.")
        wanted |= {"subject": row["claim_subject"], "claim_subject": None, "claim_label": None}
    elif link == "remove":
        wanted |= {"subject": None, "claim_subject": None, "claim_label": None}
    store.update("planning_people", "person_id", project_id, person_id, wanted | {"updated_by": actor, "updated_at": now_iso()})


# ---- areas -----------------------------------------------------------------------------------------------------------

def areas_of_issue(row: dict[str, Any]) -> set[str]:
    """Components, or labels when the issue has none."""
    return {name.strip().lower() for name in json.loads(row["components_json"]) or json.loads(row["labels_json"])}


def areas_of_person(person: dict[str, Any], issues: list[dict[str, Any]]) -> set[str]:
    """What an operator entered, or the areas of at least two of the person's issues."""
    if person["area"]:
        return {part.strip().lower() for part in re.split(r"[,;]", person["area"]) if part.strip()}
    counts: dict[str, int] = {}
    for row in issues:
        if row["assignee"] == person["jira_name"]:
            for area in areas_of_issue(row):
                counts[area] = counts.get(area, 0) + 1
    return {area for area, count in counts.items() if count >= MIN_AREA_ISSUES}
