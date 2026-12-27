"""One list, ordered by code and explained by the model (.archcore/planning/planning.spec.md clauses 7-13 and F4)."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json

import pytest

from planning import candidates, priority, recommendation, service
from planning.store import Conflict, PlanningStore, new_id
from tests.planning_fixtures import item, item_ids, no_evidence, seeded

TODAY = date(2027, 1, 10)


@pytest.fixture
def store(tmp_path) -> PlanningStore:
    return seeded(tmp_path / "planning.sqlite",
                  item("Search", due_on="2027-01-15", size="M", goal="Grow", priority="high", jira_key="SHOP-1", owner="Ann de Vries"),
                  item("Gift cards", due_on="2027-06-01", size="L"), item("Later", start_on="2027-04-01", due_on="2027-01-01", priority="highest"),
                  item("Waiting", status="blocked", priority="highest"), item("Finished", status="done"), item("Refunds", size="5p"))


def build(store, evidence=no_evidence, on=TODAY):
    return candidates.build(store, "shop", today=on, evidence=evidence)


def add_request(store, title, **fields) -> str:
    identity = new_id("prq")
    store.insert("planning_requests", {"request_id": identity, "project_id": "shop", "title": title, "status": "open", "created_by": "bob@example.com",
                                       "created_at": "2027-01-01"} | fields)
    return f"request:{identity}"


def suggest(store, kind, left, right, status="confirmed"):
    store.insert("planning_suggestions", {"suggestion_id": new_id("psg"), "project_id": "shop", "kind": kind, "candidate_id": left, "target_id": right,
                                          "status": status, "created_at": "2027-01-01"})


def titles(ranking) -> list[str]:
    return [row["title"] for row in ranking["rows"]]


def pack(*rows, coverage=None):
    return lambda _project: {"items": [{"id": identity, "title": title, "score": score, "source": "sentry", "facts": {"owner_sub": "secret-owner"}}
                                       for identity, title, score in rows], "coverage": coverage or {}}


def test_every_row_shows_the_parts_of_its_score(store):
    ranking = build(store)
    assert titles(ranking) == ["Search", "Refunds", "Gift cards", "Later", "Waiting"], "finished work is left out, waiting work comes last"
    first = ranking["rows"][0]
    assert {part["part"]: part["points"] for part in first["parts"]} == {"goals": 20, "date": 26, "priority": 18, "evidence": 0, "size": 3}
    assert first["score"] == 67
    assert [part["reason"] for part in first["parts"]] == [
        "Serves “Grow” (medium).", "Due in 5 days (2027-01-15).", "Priority high.", "No problem found by DIA is linked to it.", "Medium task (M)."]
    waits = {row["title"]: row["waits"] for row in ranking["rows"]}
    assert waits == {"Search": None, "Gift cards": None, "Refunds": None, "Later": "It is planned to start on 2027-04-01.",
                     "Waiting": "It is blocked or on hold."}


def test_the_same_inputs_give_the_same_order(store):
    for title in ("b", "a", "C"):
        add_request(store, title)
    first = build(store)
    assert all(build(store) == first for _ in range(3))
    assert titles(first)[3:6] == ["a", "b", "C"], "equal scores are ordered by title"


def test_records_with_one_jira_key_count_once(store):
    asked = add_request(store, "Find products", jira_key="SHOP-1", due_on="2027-01-11", priority="low")
    ranking = build(store)
    rows = [row for row in ranking["rows"] if row["jira_key"] == "SHOP-1"]
    assert len(rows) == 1 and rows[0]["title"] == "Search" and rows[0]["merged"] == [{"id": asked, "source": "request", "title": "Find products"}]
    assert (rows[0]["due_on"], rows[0]["priority"]) == ("2027-01-11", "high"), "the most urgent value counts"


def test_a_duplicate_counts_once_only_after_a_person_confirmed_it(store):
    asked, ids = add_request(store, "Vouchers"), item_ids(store)
    suggest(store, "duplicate", ids["Gift cards"], asked, status="suggested")
    assert "Vouchers" in titles(build(store))
    store.update("planning_suggestions", "project_id", "shop", "shop", {"status": "confirmed"})
    assert "Vouchers" not in titles(build(store))


def test_a_goal_link_counts_only_after_a_person_confirmed_it(store):
    goal, ids = store.rows("planning_goals", "shop")[0]["goal_id"], item_ids(store)
    before = build(store)
    suggest(store, "goal", ids["Refunds"], goal, status="suggested")
    assert build(store) == before
    store.update("planning_suggestions", "project_id", "shop", "shop", {"status": "confirmed"})
    after = next(row for row in build(store)["rows"] if row["title"] == "Refunds")
    assert after["parts"][0]["points"] == 20


def test_evidence_joins_the_list_and_a_missing_source_is_named(store):
    evidence = pack(("sentry:1", "TypeError in cart", 60.0), coverage={"gate": {"status": "unavailable", "reason": "The module Regression check is switched off."}})
    ranking = build(store, evidence)
    row = next(row for row in ranking["rows"] if row["source"] == "evidence")
    assert (row["id"], row["score"], row["origin"]) == ("evidence:sentry:1", 20.0, "sentry")
    assert ranking["coverage"]["evidence"] == {"status": "ok", "count": 1, "unavailable": ["The module Regression check is switched off."]}
    assert "secret-owner" not in json.dumps(ranking)

    def broken(_project):
        raise RuntimeError("password=hunter2")
    assert build(store, broken)["coverage"]["evidence"] == {"status": "unavailable", "reason": "The problems DIA found could not be read."}


def test_without_check_ins_the_list_is_complete_and_says_what_is_off(store, monkeypatch):
    monkeypatch.setenv("DIA_MODULES", "planning")
    ranking = candidates.build(store, "shop", today=TODAY)
    assert len(ranking["rows"]) == 5
    assert ranking["coverage"]["evidence"]["status"] == "off" and "Check-ins and improvement plan is switched off" in ranking["coverage"]["evidence"]["reason"]


def test_capacity_marks_what_fits_and_guesses_no_size(store):
    assert {row["fit"] for row in build(store)["rows"]} == {None}, "nobody entered capacity"
    for label, days, first, last in (("Ann de Vries", 8, "2027-01-04", "2027-01-19"), ("Team", 100, "2027-06-01", "2027-06-30")):
        store.insert("planning_capacity", {"capacity_id": new_id("pcp"), "project_id": "shop", "label": label, "days": days, "starts_on": first, "ends_on": last,
                                           "created_by": "olga", "created_at": "2027-01-01"})
    ranking = build(store)
    assert ranking["capacity_days"] == 5.0, "10 of the entry's 16 days fall in the next two weeks"
    assert {row["title"]: row["fit"] for row in ranking["rows"]} == {
        "Search": "fits", "Refunds": "unknown", "Gift cards": "over", "Later": None, "Waiting": None}


@pytest.mark.parametrize("due, points", [("2027-01-09", 35), ("2027-01-10", 30), ("2027-01-17", 26), ("2027-01-24", 20), ("2027-02-09", 12),
                                         ("2027-04-10", 5), ("2027-04-11", 0), (None, 0)])
def test_date_points(due, points):
    assert priority._date(due, TODAY)["points"] == points


# ---- the model -------------------------------------------------------------------------------------------------------

@pytest.fixture
def model(monkeypatch):
    """Consent and a configured model are separate switches; ``ask`` answers and records the prompts."""
    prompts: list[str] = []
    monkeypatch.setattr("runtime.llm.remote_configured", lambda: True)

    def ask(answer):
        def call(prompt, **options):
            prompts.append(prompt + options["system"])
            assert options["fallback_to_local"] is False and options["provider"] == "remote"
            if isinstance(answer, Exception):
                raise answer
            return json.dumps(answer(prompt) if callable(answer) else answer), "gpt-test", "remote"
        return call
    ask.prompts = prompts
    return ask


def recommend(store, call, evidence=no_evidence):
    service.recommend(store, "shop", actor="olga", model_call=call, on=TODAY, evidence=evidence)
    return service.view(store, "shop")


def test_without_consent_nothing_reaches_the_model(store, model):
    found = recommend(store, model({"summary": "x"}))
    assert model.prompts == [] and found["model_note"] == service.CONSENT_OFF and len(found["rows"]) == 5
    store.set_model_consent("shop", True, actor="admin")
    assert recommend(store, model({"summary": "Do search first."}))["summary"] == "Do search first." and len(model.prompts) == 1
    store.set_model_consent("shop", False, actor="admin")
    recommend(store, model({"summary": "x"}))
    assert len(model.prompts) == 1


def test_the_model_cannot_reorder_or_cite_an_unknown_id(store, model):
    store.set_model_consent("shop", True, actor="admin")
    ids, goal = item_ids(store), store.rows("planning_goals", "shop")[0]["goal_id"]
    answer = {"summary": "S", "items": [{"id": ids["Later"], "why": "First!", "position": 1}, {"id": "item:made-up", "why": "x"}, "text"],
              "goal_links": [{"id": ids["Refunds"], "goal_id": goal, "why": "Money"}, {"id": ids["Refunds"], "goal_id": "pgl_made_up"},
                             {"id": "item:made-up", "goal_id": goal}, {"id": ids["Search"], "goal_id": goal, "why": "already linked"}, {"id": ["x"], "goal_id": goal}],
              "duplicates": [{"ids": [ids["Refunds"], ids["Gift cards"]], "why": "Same"}, {"ids": [ids["Refunds"], "item:x"]}, {"ids": [ids["Refunds"], ids["Refunds"]]}]}
    order = titles(build(store))
    found = recommend(store, model(answer))
    assert titles(found) == order
    assert {row["title"]: row["note"] for row in found["rows"] if row["note"]} == {"Later": {"why": "First!", "risks": [], "missing": []}}
    assert sorted((row["kind"], row["title"], row["target_title"]) for row in found["suggestions"])[1] == ("goal", "Refunds", "Grow")
    assert len(found["suggestions"]) == 2


def test_no_prompt_holds_a_name_an_address_or_a_secret(store, model):
    store.set_model_consent("shop", True, actor="admin")
    add_request(store, "Call Ann about vouchers", detail="Ask ann@example.com; api_key=sk-1234567890abcdef1234 and DE VRIES")
    store.insert("planning_capacity", {"capacity_id": "c", "project_id": "shop", "label": "Bob Jansen", "days": 3, "starts_on": "2027-01-10", "ends_on": "2027-01-12",
                                       "created_by": "olga", "created_at": "2027-01-01"})
    store.insert("planning_goals", {"goal_id": "g", "project_id": "shop", "kind": "constraint", "title": "Bob is away in May", "importance": "medium",
                                    "created_by": "olga", "created_at": "2027-01-01"})
    recommend(store, model({"summary": "S"}), pack(("checkin:1", "Error for Jansen", 9.0)))
    prompt = model.prompts[0]
    assert "vouchers" in prompt and "is away in May" in prompt and '"available_days_next_two_weeks": 3' in prompt
    for private in ("Ann", "Vries", "VRIES", "Bob", "Jansen", "example.com", "olga", "secret-owner", "sk-1234567890"):
        assert private not in prompt, private


@pytest.mark.parametrize("failure, note", [(RuntimeError("prompt text"), "could not complete the answer"), (TimeoutError(), "took too long"),
                                           ({"other": 1}, "no usable reasons"), ({"summary": 3, "items": "x"}, "no usable reasons")])
def test_a_failed_model_leaves_the_ranking(store, model, failure, note):
    store.set_model_consent("shop", True, actor="admin")
    found = recommend(store, model(failure))
    assert len(found["rows"]) == 5 and note in found["model_note"] and "complete without its reasons" in found["model_note"]
    assert "prompt text" not in found["model_note"]


def test_a_long_list_stays_within_the_prompt(tmp_path, model):
    store = seeded(tmp_path / "p.sqlite", *[item(f"Item {number} " + "word " * 40, detail="text " * 200) for number in range(60)])
    prompt, known = recommendation.build_prompt(build(store), candidates.local_inputs(store, "shop"))
    assert 5 < len(known) <= recommendation.MAX_CANDIDATES and len(prompt) < recommendation.MAX_PROMPT_CHARS + 2_500


def test_items_from_text_name_their_passage_and_nothing_is_invented(model):
    passages = [{"id": "p1", "text": "SHOP-9: we rebuild the cart with Ann in spring."}, {"id": "p2", "text": "The shop opened in 2001."}]
    found = recommendation.items_from_passages(passages, {"Ann"}, model({"items": [
        {"title": "Rebuild the cart", "passage_id": "p1", "due_on": "2027-05-01"}, {"title": "Ghost", "passage_id": "p9"}, {"passage_id": "p2"}]}))
    assert [(row["title"], row["detail"], row["jira_key"], row["due_on"]) for row in found] == [
        ("Rebuild the cart", passages[0]["text"], "SHOP-9", None)]
    assert "Ann" not in model.prompts[0]
    with pytest.raises(recommendation.ModelAnswerError, match="no planned work"):
        recommendation.items_from_passages(passages, set(), model({"items": []}))


# ---- decisions -------------------------------------------------------------------------------------------------------

def decide(store, found, title, action, reason="Because", before=None, actor="olga"):
    ids = {row["title"]: row["id"] for row in found["rows"] + found["rejected_rows"]}
    service.decide(store, "shop", found["recommendation_id"], ids[title], action, actor=actor, reason=reason, before_id=ids.get(before))
    return service.view(store, "shop")


def test_a_decision_records_who_why_and_on_which_inputs(store):
    found = recommend(store, None)
    after = decide(store, found, "Search", "accept", reason="")
    assert after["rows"][0]["decision"]["actor"] == "olga"
    decide(store, found, "Gift cards", "reject", reason="No budget", actor="omar")
    row = store.decisions("shop")[0]
    assert (row["actor"], row["reason"], row["action"], row["title"], row["version"]) == ("omar", "No budget", "reject", "Gift cards", 1)
    assert row["inputs_hash"] == found["inputs_hash"] and row["row"]["score"] == 0.0 and len(row["row"]["parts"]) == 5
    for action in ("reject", "move"):
        with pytest.raises(ValueError, match="Say why"):
            decide(store, found, "Search", action, reason="")


def test_a_rejected_item_stays_away_until_it_is_reopened(store):
    found = recommend(store, None)
    after = decide(store, found, "Refunds", "reject")
    assert "Refunds" in titles(after) and not after["inputs_changed"], "it stays visible on the list it was rejected on"
    again = recommend(store, None)
    assert "Refunds" not in titles(again) and [row["title"] for row in again["rejected_rows"]] == ["Refunds"]
    decide(store, again, "Refunds", "reopen", reason="")
    assert "Refunds" in titles(recommend(store, None))


def test_a_move_changes_this_list_and_keeps_the_computed_place(store):
    found = recommend(store, None)
    after = decide(store, found, "Gift cards", "move", before="Search")
    after = decide(store, after, "Search", "move", before=None)
    assert titles(after) == ["Gift cards", "Refunds", "Later", "Waiting", "Search"]
    assert [(row["computed_position"], row.get("moved", False)) for row in after["rows"]] == [(3, True), (2, False), (4, False), (5, False), (1, True)]
    assert titles(recommend(store, None))[0] == "Search", "a new list starts from the computed order"


def test_a_decision_on_an_older_list_is_refused(store):
    old = recommend(store, None)
    recommend(store, None)
    with pytest.raises(Conflict, match="newer recommendation"):
        decide(store, old, "Search", "accept")
    with pytest.raises(KeyError):
        service.decide(store, "other", old["recommendation_id"], "item:x", "accept", actor="olga")


def test_the_list_says_when_its_inputs_changed(store):
    assert recommend(store, None)["inputs_changed"] is False
    add_request(store, "New wish")
    assert service.view(store, "shop")["inputs_changed"] is True
    assert recommend(store, None)["inputs_changed"] is False


def test_old_lists_go_but_not_the_ones_with_decisions(store, monkeypatch):
    monkeypatch.setattr("planning.store.KEPT_RECOMMENDATIONS", 2)
    decide(store, recommend(store, None), "Search", "accept")
    for _ in range(4):
        recommend(store, None)
    assert [row["version"] for row in store.rows("planning_recommendations", "shop", "version")] == [1, 4, 5]


def test_nothing_to_rank(tmp_path):
    with pytest.raises(service.NothingToRank, match="Import a roadmap or add a request"):
        service.recommend(PlanningStore(tmp_path / "p.sqlite"), "shop", actor="olga", on=TODAY, evidence=no_evidence)


def test_open_check_ins_reach_the_list_through_the_real_evidence(store, tmp_path, monkeypatch):
    from checkins import store as checkin_store
    from tests import plan_fakes

    monkeypatch.setenv("DIA_MODULES", "planning,check-ins")
    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path / "root"))
    plan_fakes.checkin(checkin_store.CheckInStore(), "TypeError in cart", project_id="shop", created=datetime.now(timezone.utc).isoformat())
    ranking = candidates.build(store, "shop", today=TODAY)
    row = next(row for row in ranking["rows"] if row["source"] == "evidence")
    assert row["score"] > 0 and row["title"] and ranking["coverage"]["evidence"]["status"] == "ok"
