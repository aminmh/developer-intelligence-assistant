"""The live and the newest version, and who calls a route in each. Spec: .archcore/linked-repositories/linked-repositories.spec.md"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from projects.linked_versions import choose_live, kept_revisions, live_options, versions
from projects.stack.store import StackStore


class Registry:
    def __init__(self, revisions, running=()):
        self.revisions, self.running = revisions, list(running)

    def project_revisions(self, project_id):
        return self.revisions.get(project_id, [])

    def latest_ready(self, project_id):
        return next(iter(self.project_revisions(project_id)), None)

    def running_deployments(self, project_id):
        return [{"environment": environment, "commit_sha": sha} for project, environment, sha in self.running if project == project_id]


def revision(name, branch, kind="git", state="ready"):
    return {"revision_id": f"rev_{name}", "commit_sha": name * 8, "source_kind": kind, "state": state, "commit": {"branch": branch}}


WEB = [revision("t", "main", kind="working_tree"), revision("n", "develop"), revision("f", "main", state="failed"), revision("m", "main"), revision("o", "main")]


@pytest.fixture
def stacks(tmp_path):
    return StackStore(tmp_path / "stack.sqlite")


def shown(registry, stacks):
    found = versions("web", registry=registry, store=stacks)
    return [found[key] and found[key]["revision_id"] for key in ("live", "newest")], found["live_unknown"]


def test_live_is_what_an_operator_named_and_never_a_guess(stacks):
    registry = Registry({"web": WEB}, [("web", "local", "o" * 8)])
    ids, why = shown(registry, stacks)
    assert ids == [None, "rev_n"] and why.startswith("No live branch")                      # something runs, but nobody called it live
    choose_live("web", "main", None, user="alice", store=stacks)
    assert shown(registry, stacks) == (["rev_m", "rev_n"], None)                            # not the working tree, not the failed one
    choose_live("web", "release", None, store=stacks)
    assert shown(registry, stacks) == ([None, "rev_n"], "No commit of release is indexed.")
    choose_live("web", None, None, store=stacks)
    assert stacks.live_choice("web") is None
    for bad in ("", 7, "a\nb"):
        with pytest.raises(ValueError):
            choose_live("web", bad, None, store=stacks)


def test_live_by_monitoring(stacks):
    registry = Registry({"web": WEB}, [("web", "production", "o" * 8), ("web", "production", "o" * 8), ("web", "staging", "n" * 8)])
    choose_live("web", None, "production", store=stacks)
    options = live_options("web", registry=registry, store=stacks)
    assert (options["live"]["revision_id"], options["live"]["chosen_by"]) == ("rev_o", "running in production")
    assert (options["branches"], options["environments"]) == (["develop", "main"], ["production", "staging"])
    registry.running.append(("web", "production", "n" * 8))
    assert shown(registry, stacks)[1] == "2 different commits are running in production."
    registry.running[:] = [("web", "production", "z" * 8)]
    assert "(zzzzzzzz) is not indexed" in shown(registry, stacks)[1]
    registry.running.clear()
    assert "nothing running in production" in shown(registry, stacks)[1]
    choose_live("web", "main", "production", store=stacks)
    assert shown(registry, stacks)[0][0] == "rev_m"                                         # the branch stands in while nothing reports


def test_cleanup_keeps_the_live_revision(stacks):
    registry = Registry({"web": WEB}, [("web", "production", "o" * 8)])
    assert kept_revisions("web", registry=registry, store=stacks) == set()
    choose_live("web", "main", "production", store=stacks)
    assert kept_revisions("web", registry=registry, store=stacks) == {"rev_m", "rev_o"}
