"""Agent attribution of commits (work-log spec 21-24, F2)."""
import pytest

from handoff import attribution


def commit(sha, *co_authors):
    return {"sha": sha, "co_authors": list(co_authors)}


def test_a_matching_co_author_marks_the_commit_agent_assisted():
    identities = ["noreply@anthropic.com", "@agents.shop.test"]
    claimed = {"cc33dd4"}
    rows = attribution.annotate("shop", [
        commit("aa11bb2" + "0" * 33, "Claude <NoReply@Anthropic.com>"),
        commit("bb22cc3" + "0" * 33, "Bot <ci@agents.shop.test>"),
        commit("cc33dd4" + "0" * 33, "Bo <bo@shop.test>"),
        commit("dd44ee5" + "0" * 33),
        {"sha": "ee55ff6" + "0" * 33, "co_authors": None},
    ], identities=lambda: identities, claimed=lambda project: claimed)
    assert [row["attribution"] for row in rows] == ["agent_assisted", "agent_assisted", "agent_claimed", "none", "unknown"]


def test_a_suffix_matches_only_a_domain_ending():
    assert attribution.is_agent("x@agents.shop.test", ["@agents.shop.test"])
    assert not attribution.is_agent("x@notagents.shop.test.evil", ["@agents.shop.test"])
    assert not attribution.is_agent(None, ["noreply@anthropic.com"])


def test_a_changed_identity_list_applies_to_the_next_read_without_rewriting(monkeypatch):
    from infra.settings_store import settings_store

    values = {"agentIdentities": ["noreply@anthropic.com"]}
    monkeypatch.setattr(settings_store, "get", lambda key, default=None: values.get(key, default))
    rows = [commit("aa11bb2", "Bot <bot@ci.test>")]
    assert attribution.annotate("shop", rows, claimed=lambda p: set())[0]["attribution"] == "none"
    values["agentIdentities"] = ["@ci.test"]
    assert attribution.annotate("shop", rows, claimed=lambda p: set())[0]["attribution"] == "agent_assisted"
    assert "attribution" not in rows[0]  # stored metadata is never rewritten


@pytest.mark.parametrize("value", ["noreply@anthropic.com", ["not an address"], ["a@b"], [5]])
def test_the_identity_setting_is_validated(value):
    with pytest.raises(ValueError):
        attribution.clean_identities(value)


def test_the_identity_setting_lowercases_and_dedupes():
    assert attribution.clean_identities(["NoReply@Anthropic.com", "noreply@anthropic.com", "@Agents.Test"]) == [
        "noreply@anthropic.com", "@agents.test"]
