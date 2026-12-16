"""history.py: what earlier reviews of a pull request found, and whether a new head fixed it."""
import pytest

from cmem_push import history, jev, records, reviewing
from fakes.model_fakes import fake_jev  # noqa: F401

KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
REPO = "acme/widget"


@pytest.fixture
def heads(git_repo):
    """Two commits of one PR: the head an earlier review saw, and the new head."""
    old = git_repo.commit("app.py", "delete(name)\n")
    new = git_repo.commit("app.py", "delete(id, tenant)\n")
    return git_repo.path, old, new


def seed(sha, *findings, round=1, reviewer="codex"):
    row = records.add_review(REPO, 7, sha, reviewer, round, findings=[])
    return records.add_findings(row, list(findings))


def outcomes():
    return {f["id"]: (f["outcome"], f["note"]) for row in records.reviews(REPO, 7) for f in row["findings"]}


def test_each_open_finding_from_an_earlier_head_is_asked_about_once_and_marked_fixed_or_left_open(heads, fake_jev):
    repo, old, new = heads
    one, two = seed(old, "[blocking] app.py:1 delete has no tenant filter", "[minor] app.py:1 no docstring")
    fake_jev.set(answers={f"f{one}": {"noul": 0.95}, f"f{two}": {"noul": 0.4}}, cost=0.002)
    run = reviewing.Run()
    lines = history.earlier(run, repo, REPO, 7, new, "the whole PR diff")
    assert outcomes() == {one: ("fixed", f"addressed by {new[:12]} (JEV 0.95)"), two: ("open", "")}
    assert lines == [
        f"head {old[:7]}, round 1, codex: [blocking] app.py:1 delete has no tenant filter (fixed: addressed by "
        f"{new[:12]} (JEV 0.95))", f"head {old[:7]}, round 1, codex: [minor] app.py:1 no docstring (open)"]
    call, = fake_jev.calls()
    assert "-delete(name)" in call["state"]["text"] and "+delete(id, tenant)" in call["state"]["text"]
    assert list(call["questions"]) == [f"f{one}", f"f{two}"] and call["questions"][f"f{one}"]["type"] == "noul"
    assert "delete has no tenant filter" in call["questions"][f"f{one}"]["instructions"]
    assert (run.jev_calls, run.jev_cost) == (1, 0.002)


def test_findings_on_this_head_and_settled_ones_are_listed_but_not_asked_about(heads, fake_jev):
    repo, old, new = heads
    fixed, dismissed = seed(old, "[blocking] a", "[blocking] b")
    records.set_finding_outcome(fixed, "fixed", "addressed earlier")
    records.set_finding_outcome(dismissed, "dismissed", "disputed: the test passed")
    seed(new, "[minor] c", round=2, reviewer="devin")
    lines = history.earlier(reviewing.Run(), repo, REPO, 7, new, "diff")
    assert fake_jev.calls() == [] and [line.rpartition(" (")[2] for line in lines] == [
        "fixed: addressed earlier)", "dismissed: disputed: the test passed)", "open)"]
    assert lines[2].startswith(f"head {new[:7]}, round 2, devin: [minor] c")
    assert history.earlier(reviewing.Run(), repo, REPO, 8, new, "diff") == []


def test_more_than_ten_findings_are_asked_in_batches_and_an_unknown_old_head_uses_the_pr_diff(heads, fake_jev):
    repo, _, new = heads
    ids = seed("c" * 40, *[f"[minor] finding {n}" for n in range(12)])
    fake_jev.set(answers={f"f{ident}": {"noul": 0.9} for ident in ids})
    history.earlier(reviewing.Run(), repo, REPO, 7, new, "the whole PR diff")
    first, second = fake_jev.calls()
    assert (len(first["questions"]), len(second["questions"])) == (10, 2)
    assert first["state"]["text"] == "the whole PR diff" and {state for state, _ in outcomes().values()} == {"fixed"}


def test_an_answer_without_a_number_leaves_the_finding_open_and_jev_out_of_reach_is_blocked(heads, fake_jev):
    repo, old, new = heads
    one, = seed(old, "[blocking] a")
    fake_jev.set(answers={f"f{one}": {"noul": "yes"}})
    asked = reviewing.Run()
    history.earlier(asked, repo, REPO, 7, new, "diff")
    assert outcomes() == {one: ("open", "")}
    assert asked.jev_calls == 1 and "1 earlier finding stays open" in asked.notes[0]  # it was asked, and says so
    fake_jev.set(mode="silent")
    run = reviewing.Run()
    with pytest.raises(jev.JevError):
        history.earlier(run, repo, REPO, 7, new, "diff")
    assert run.jev_calls == 1 and outcomes() == {one: ("open", "")}


def test_a_secret_in_what_changed_since_is_never_sent_and_the_findings_stay_open(git_repo, fake_jev):
    old = git_repo.commit("app.py", f"KEY = '{KEY}'\n")
    new = git_repo.commit("app.py", "KEY = read()\n")
    one, = seed(old, "[blocking] a key is in the code")
    run = reviewing.Run()
    lines = history.earlier(run, git_repo.path, REPO, 7, new, "diff")
    assert fake_jev.calls() == [] and outcomes() == {one: ("open", "")} and lines[0].endswith("(open)")
    assert run.notes == [f"1 earlier finding was not checked against the new head: what changed since {old[:7]} "
                         "matches a secret pattern"]


def test_only_the_newest_findings_are_listed_when_there_are_many(heads, fake_jev):
    repo, _, new = heads
    seed(new, *[f"[minor] finding {n} " + "x" * 400 for n in range(45)])
    lines = history.earlier(reviewing.Run(), repo, REPO, 7, new, "diff")
    assert len(lines) == history.LISTED + 1 and lines[0] == "(5 older findings are not listed)"
    assert "finding 44" in lines[-1] and all(len(line) < 400 for line in lines)


def test_a_disproven_finding_is_listed_with_its_whole_evidence_and_the_list_stays_small_enough_to_score(heads, fake_jev):
    repo, old, new = heads
    why = "disputed: the test claude-opus-5-5 wrote for it (tests/unit/test_the_tenant_filter_of_delete.py) passes on this head"
    one, = seed(old, "[blocking] a")
    records.set_finding_outcome(one, "dismissed", why)
    assert history.earlier(reviewing.Run(), repo, REPO, 7, new, "diff")[0].endswith(f"[blocking] a (dismissed: {why})")
    for ident in seed(old, *[f"[blocking] finding {n} " + "x" * 400 for n in range(40)]):
        records.set_finding_outcome(ident, "dismissed", "disputed: " + "y" * 900)
    lines = history.earlier(reviewing.Run(), repo, REPO, 7, new, "diff")
    assert sum(map(len, lines)) <= history.LIST_CHARS + 60 and "finding 39" in lines[-1]
    assert lines[0] == f"({41 - len(lines) + 1} older findings are not listed)" and lines[-1].endswith("...)")


def test_a_confirmed_finding_does_not_tell_a_model_where_its_test_is_kept(heads, fake_jev):
    repo, old, new = heads
    one, two = seed(old, "[blocking] a", "[blocking] b")
    records.set_finding_outcome(one, "open", str(repo / "proofs" / "test_a.py"))
    records.set_finding_outcome(two, "open", "unproven: no router")
    assert [line.rpartition("[blocking] ")[2] for line in history.listed(REPO, 7, old)] == [
        "a (open: confirmed by a failing test)", "b (open: unproven: no router)"]
    assert history.listed(REPO, 7, new) == [] and not history.settled(REPO, 7, old) and not history.settled(REPO, 7, new)
    records.set_finding_outcome(one, "fixed", "addressed")
    records.set_finding_outcome(two, "dismissed", "not real")
    assert history.settled(REPO, 7, old)


def test_one_unusable_answer_keeps_only_its_own_finding_open_and_the_usable_ones_are_applied(heads, fake_jev):
    repo, old, new = heads
    one, two, three = seed(old, "[blocking] a", "[blocking] b", "[minor] c")
    fake_jev.set(answers={f"f{one}": {"noul": 0.95}, f"f{two}": {"noul": "yes"}, f"f{three}": {"noul": 0.2}})
    asked = reviewing.Run()
    history.earlier(asked, repo, REPO, 7, new, "diff")
    assert outcomes() == {one: ("fixed", f"addressed by {new[:12]} (JEV 0.95)"), two: ("open", ""), three: ("open", "")}
    assert asked.jev_calls == 1 and len(asked.notes) == 1
    assert asked.notes[0].startswith("1 earlier finding stays open: JEV gave no usable answer for: f")
