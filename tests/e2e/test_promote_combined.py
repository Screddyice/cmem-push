"""Which pull requests a promotion takes along: two that touch the same file need a combined review, and
the issues they named are listed once production has them."""
import json

from cmem_push import ledger, promotion
from fakes.stage_fakes import hub, preflight  # noqa: F401

from test_promote_gates import promote

INTEGRATION = "cmem-push/integration"


def land(run_cli, hub, *prs):
    """Land pull requests through stage, and let a trusted account say staging is good."""
    for number, files, more in prs:
        hub.open(number, files=files, **more)
        code, _, err = run_cli("stage", "--repo", hub.repo.path)
        assert code == 0, err
    tip = hub.tip("staging")
    hub.status(tip, "cmem-push/staging", "success", "boss")
    return tip


def test_two_pull_requests_on_one_file_need_a_combined_review(run_cli, hub, preflight):
    before = hub.tip("main")
    tip = land(run_cli, hub, (1, {"shared.txt": "a\n", "one.txt": "1\n"}, {}), (2, {"shared.txt": "a\nb\n"}, {}),
               (3, {"three.txt": "3\n"}, {}))
    code, found, err = promote(run_cli, hub)
    assert code == 1 and hub.tip("main") == before and preflight.asked() == []
    assert found["prs"] == [1, 2, 3] and found["overlap"] == {"shared.txt": [1, 2]}
    assert found["refused"] == [f"#1 and #2 both changed shared.txt, so staging needs a combined review "
                                f"(cmem-push preflight --review): no {INTEGRATION} status on {tip[:8]}"]
    hub.status(tip, INTEGRATION, "success", "mallory")
    code, found, _ = promote(run_cli, hub)
    assert code == 1 and "is from mallory, who is neither an admin nor a trusted reviewer" in found["refused"][0]
    hub.status(tip, INTEGRATION, "success", "boss")
    code, found, err = promote(run_cli, hub)
    assert code == 0 and hub.tip("main") == tip, err


def test_the_known_findings_a_combined_review_let_through_are_named(run_cli, hub, preflight):
    tip = land(run_cli, hub, (1, {"shared.txt": "a\n"}, {}), (2, {"shared.txt": "a\nb\n"}, {}))
    said = "combined review: pass with 2 known findings (#12 #13): no blocking finding"
    hub.status(tip, INTEGRATION, "success", "boss", description=said)
    hub.status(tip, "cmem-push/staging", "failure", "boss")
    code, found, err = promote(run_cli, hub)
    assert code == 1 and found["combined"] == said and said in err, "also when something else holds it"
    hub.status(tip, "cmem-push/staging", "success", "boss")
    hub.status(tip, INTEGRATION, "failure", "boss", description="combined review: fail: a finding")
    code, found, err = promote(run_cli, hub)
    assert code == 1 and found["combined"] == "" and err.count("combined review: fail: a finding") == 1
    hub.status(tip, INTEGRATION, "success", "boss", description=said)
    code, found, err = promote(run_cli, hub)
    assert code == 0 and hub.tip("main") == tip and found["combined"] == said, err
    assert said in err


def test_with_no_overlap_the_status_is_not_needed_and_the_report_says_so(run_cli, hub, preflight):
    tip = land(run_cli, hub, (1, None, {}), (2, None, {}))
    code, found, err = promote(run_cli, hub)
    assert code == 0 and hub.tip("main") == tip and found["overlap"] == {} and found["prs"] == [1, 2]
    assert "takes #1, #2 to main; no two of them touch the same file, so no combined review is needed" in err
    assert ledger.last("promote")["detail"]["prs"] == [1, 2]


def test_a_file_every_pull_request_touches_or_that_is_built_is_no_overlap(run_cli, hub, preflight):
    """Every PR updates README.md by this tool's own rule, and generated files are rebuilt, so neither says
    two changes meet."""
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"paths": {"generated": ["dist/"]}}))
    tip = land(run_cli, hub, (1, {"README.md": "a\n", "dist/app.js": "1\n"}, {}),
               (2, {"README.md": "a\nb\n", "dist/app.js": "2\n"}, {}))
    code, found, err = promote(run_cli, hub)
    assert code == 0 and hub.tip("main") == tip and found["overlap"] == {}, err
    assert promotion.overlap({1: {"README.md"}, 2: {"README.md"}}, []) == {"README.md": [1, 2]}, "unless set so"


def test_overlap_leaves_out_the_ignored_globs_and_nothing_else():
    changed = {1: {"README.md", "docs/a.md", "src/x.py"}, 2: {"README.md", "docs/a.md", "src/x.py"}, 3: {"src/x.py"}}
    assert promotion.overlap(changed, ["README.md", "docs/"]) == {"src/x.py": [1, 2, 3]}
    assert promotion.overlap(changed, [{"glob": "src/*.py"}]) == {"README.md": [1, 2], "docs/a.md": [1, 2]}


def test_a_commit_from_no_pull_request_is_named(run_cli, hub, preflight):
    land(run_cli, hub, (1, None, {}))
    hub.repo.git("fetch", "-q", "origin")
    hub.repo.git("checkout", "-q", "-B", "work", "origin/staging")
    sha = hub.repo.commit("pushed.txt", "by hand\n", "pushed straight to staging")
    hub.repo.git("push", "-q", "origin", "work:staging")
    hub.repo.git("checkout", "-q", "main")
    hub.status(sha, "cmem-push/staging", "success", "boss")
    code, found, err = promote(run_cli, hub)
    assert code == 0 and found["prs"] == [1], err
    assert found["warnings"] == [f"no merged pull request was found for 1 commit on staging: {sha[:8]}"]


def test_the_issues_the_pull_requests_named_are_listed_with_those_still_open(run_cli, hub, preflight):
    land(run_cli, hub, (1, None, {"closes": [11]}), (2, None, {"body": "Fixes #12 and resolves: #13. See #99."}))
    hub.set(issues={"11": "closed", "12": "closed", "13": "open"})
    code, found, err = promote(run_cli, hub)
    assert code == 0, err
    assert found["issues"] == [{"number": 11, "pr": 1, "state": "closed"}, {"number": 12, "pr": 2, "state": "closed"},
                               {"number": 13, "pr": 2, "state": "open"}]
    assert "issues named by these pull requests: #11 closed, #12 closed, #13 still open" in err


def test_issues_that_cannot_be_read_are_a_warning_after_a_good_promotion(run_cli, hub, preflight):
    tip = land(run_cli, hub, (1, None, {"closes": [11]}))
    hub.set(fail=[{"match": r"issues/11", "stderr": "gh: bad gateway (HTTP 502)"}])
    code, found, err = promote(run_cli, hub)
    assert code == 0 and hub.tip("main") == tip and found["issues"] == []
    assert any(w.startswith("the issues these pull requests named could not be read") for w in found["warnings"])
