"""A stack `pr --split` opened lands without a person: stage marks each later part, which `pr` left a
draft, ready for review right before it lands it. Every other draft stays a draft."""
import json

from cmem_push import opening
from fakes.stage_fakes import RED, hub  # noqa: F401

SLUG = "acme/widget"
BODY = f"{opening.START}\n## What changes\n\nPart of a split change.\n{opening.END}\n"

STAYS_DRAFT = "stays a draft: stage marks it ready for review only when nothing else holds it"


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def split(hub, parts=3, **over):
    """A stack as `pr --split` opens it: part 1 ready for review, every later part a draft on the one before."""
    shas = [hub.open(1, head="feat/big-part-1", files={"a.txt": "1\n"}, title="Big (part 1 of 3)", body=BODY)]
    for k in range(2, parts + 1):
        shas.append(hub.open(k, base=f"feat/big-part-{k - 1}", head=f"feat/big-part-{k}", draft=True, body=BODY,
                             title=f"Big (part {k} of 3)", files={f"part{k}.txt": f"{k}\n"}, **over))
    return shas


def test_a_split_stack_lands_bottom_up_in_one_run_with_each_draft_marked_ready_just_before_it_lands(run_cli, hub):
    shas = split(hub)
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [(pr["number"], pr["sha"]) for pr in found["landed"]] == list(zip([1, 2, 3], shas))
    assert found["readied"] == [2, 3] and found["skipped"] == []
    did = [(call["argv"][1], call["argv"][2]) for call in hub.calls(r"^pr (edit|ready|merge) ")]
    assert did == [("merge", "1"), ("edit", "2"), ("ready", "2"), ("merge", "2"), ("edit", "3"), ("ready", "3"),
                   ("merge", "3")]
    assert not hub.pr(2)["draft"] and not hub.pr(3)["draft"]
    assert "landed      #2 Big (part 2 of 3)" in err and "marked ready for review: #2, #3" in err


def test_a_dry_run_says_the_draft_would_be_marked_ready_and_changes_nothing(run_cli, hub):
    hub.open(2, head="feat/big-part-2", draft=True, body=BODY)
    code, found, err = stage(run_cli, hub, "--dry-run")
    assert code == 0 and [(pr["number"], pr["draft"]) for pr in found["ready"]] == [(2, True)]
    assert "would land  #2 Change 2" in err and "once it is marked ready for review" in err
    assert hub.calls(r"^pr (ready|merge)") == [] and hub.pr(2)["draft"]


def test_our_draft_that_is_not_otherwise_ready_stays_a_draft_and_the_dry_run_says_why(run_cli, hub):
    hub.open(2, head="feat/big-part-2", draft=True, body=BODY, checks=RED)
    code, found, err = stage(run_cli, hub, "--dry-run")
    assert code == 0 and found["ready"] == []
    assert found["skipped"][0]["reasons"] == ["checks failing: tests", STAYS_DRAFT]
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == [] and hub.calls(r"^pr (ready|merge)") == [] and hub.pr(2)["draft"]


def test_a_draft_with_the_hold_label_stays_a_draft(run_cli, hub):
    hub.open(2, head="feat/big-part-2", draft=True, body=BODY, labels=["hold"])
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == [] and hub.pr(2)["draft"] and hub.calls(r"^pr (ready|merge)") == []
    assert found["skipped"][0]["reasons"] == ["has the hold label", STAYS_DRAFT]


def test_a_draft_from_a_fork_stays_a_draft_even_when_it_looks_like_one_of_ours(run_cli, hub):
    hub.open(2, head="feat/big-part-2", draft=True, body=BODY, fork=True)
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == [] and hub.pr(2)["draft"] and hub.calls(r"^pr (ready|merge)") == []
    assert found["skipped"][0]["reasons"] == ["is a draft"]


def test_a_draft_this_tool_did_not_open_stays_a_draft(run_cli, hub):
    hub.open(2, head="feat/mine", draft=True, body=BODY)            # a person's own draft
    hub.open(3, head="feat/big-part-3", draft=True, body="my words")  # named like a part, with no `pr` description
    hub.open(4, head="feat/big-part-1", draft=True, body=BODY)      # a part 1 is a draft only when a person asked
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == [] and hub.calls(r"^pr (ready|merge)") == []
    assert [(pr["number"], pr["reasons"]) for pr in found["skipped"]] == [(n, ["is a draft"]) for n in (2, 3, 4)]
    assert all(hub.pr(n)["draft"] for n in (2, 3, 4))


def test_a_draft_github_will_not_mark_ready_is_skipped_and_not_merged(run_cli, hub):
    hub.open(2, head="feat/big-part-2", draft=True, body=BODY)
    hub.set(fail=[{"match": r"^pr ready 2 ", "stderr": "GraphQL: Resource not accessible by integration"}])
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == [] and hub.calls(r"^pr merge") == [] and found["readied"] == []
    assert found["skipped"][0]["reasons"] == ["GitHub refused to mark it ready for review: GraphQL: Resource not "
                                              "accessible by integration"]
