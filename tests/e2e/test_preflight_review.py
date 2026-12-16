"""End to end: `preflight --review`, the combined review that sets cmem-push/integration on the staging
commit it reviewed. The jury, JEV and gh are fakes; nothing reaches the network."""
import json

import pytest

from cmem_push import ledger

from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401
from fakes.preflight_fakes import shop  # noqa: F401

STATUS = r"^api repos/acme/widget/statuses/"
INTEGRATION = "context=cmem-push/integration"
SAFE = {"safe_to_merge": {"noul": 0.9}}


@pytest.fixture
def scene(shop, fake_gh, fake_jury, fake_jev, monkeypatch):
    """octo may write to the repo; staging has one change production does not, from pull request 4."""
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    fake_gh.rule(r"^api repos/acme/widget/collaborators/octo/permission$", {"permission": "write"})
    fake_gh.rule(STATUS, {"id": 1})
    fake_gh.rule(r"/commits/[0-9a-f]+/pulls$", [{"number": 4, "merged_at": "2026-12-01T00:00:00Z"}])
    fake_gh.rule(r"/check-runs", {"total_count": 1, "check_runs": [
        {"name": "tests", "status": "completed", "conclusion": "success"}]})
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    shop.head = shop.on("staging", {"app.py": "def add(a, b):\n    return a + b\n"}, "add")
    shop.push()
    return shop


def review(run_cli, scene, *more):
    code, out, err = run_cli("preflight", "--review", "--repo", scene.path, "--json", *more)
    return code, json.loads(out), err


def posted(fake_gh):
    return [" ".join(call["argv"]) for call in fake_gh.calls(STATUS)]


def test_a_clean_combined_review_sets_integration_success_on_the_staging_commit_it_read(run_cli, scene, fake_gh,
                                                                                        fake_jury):
    code, answer, err = review(run_cli, scene)
    assert code == 0, err
    assert answer["from"] == scene.head and answer["outcome"] == "pass" and answer["status"] == "success"
    status, = posted(fake_gh)
    assert f"statuses/{scene.head} --method POST" in status and INTEGRATION in status and "state=success" in status
    asked, = fake_jury.calls("ask_peer")
    assert "app.py" in json.dumps(asked) and "#4" in json.dumps(asked), "the reviewer saw the diff and the PRs in it"
    assert "cmem-push/preflight" not in status, "the review sets its own status and no other"


def test_a_blocking_finding_fails_it(run_cli, scene, fake_gh, fake_jury):
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    code, answer, err = review(run_cli, scene)
    assert code == 1 and answer["outcome"] == "fail", err
    blocking, = [item for one in answer["rounds"] for item in one["findings"] if item["severity"] == "blocking"]
    assert blocking["state"] == "unproven", "put to the proof before it blocked (this repo has no test command)"
    assert "[blocking] app.py:7 the delete has no tenant filter (unproven: no test command is set" in err
    status, = posted(fake_gh)
    assert f"statuses/{scene.head}" in status and INTEGRATION in status and "state=failure" in status


@pytest.mark.parametrize("chain", [[], ["claude"]], ids=["no reviewer", "only the author's own family"])
def test_with_no_model_to_ask_it_is_blocked_and_sets_no_status(run_cli, scene, fake_gh, fake_jury, chain):
    fake_jury.set(chain=chain, peers={"claude": APPROVE})
    code, answer, err = review(run_cli, scene)
    assert code == 3 and answer["ok"] is False, err
    assert posted(fake_gh) == [] and fake_jury.calls("ask_peer") == []


def test_with_no_score_it_is_blocked_and_sets_no_status(run_cli, scene, fake_gh, fake_jev):
    fake_jev.set(mode="exit")
    code, _, err = review(run_cli, scene)
    assert code == 3, err
    assert posted(fake_gh) == []


def test_a_diff_with_a_secret_is_sent_to_no_model_and_fails(run_cli, scene, fake_gh, fake_jury, fake_jev):
    head = scene.on("staging", {"keys.txt": "AKIA" + "ABCDEFGHIJKLMNOP\n"}, "oops")
    scene.push()
    code, answer, err = review(run_cli, scene)
    assert code == 1 and answer["outcome"] == "fail" and "secret" in answer["reason"], err
    assert fake_jury.calls("ask_peer") == [] and fake_jev.calls() == []
    status, = posted(fake_gh)
    assert f"statuses/{head}" in status and INTEGRATION in status and "state=failure" in status


def test_no_publish_reviews_and_sets_nothing(run_cli, scene, fake_gh):
    code, answer, err = review(run_cli, scene, "--no-publish")
    assert code == 0 and answer["status"] == "not set: --no-publish", err
    assert posted(fake_gh) == []


def test_staging_with_nothing_new_has_nothing_to_review(run_cli, scene, fake_gh, fake_jury):
    scene.push("staging:main")
    code, answer, err = review(run_cli, scene)
    assert code == 0 and answer["outcome"] == "nothing", err
    assert posted(fake_gh) == [] and fake_jury.calls("ask_peer") == []


@pytest.mark.parametrize("more", [("--pr", "4"), ("--from", "staging", "--to", "main")])
def test_it_reviews_staging_and_nothing_else(run_cli, scene, more):
    code, _, err = review(run_cli, scene, *more)
    assert code == 2 and "--review" in err


FILES = ["docs/alpha.txt", "docs/beta.txt", "docs/gamma.txt"]
BETA = "+docs/beta.txt line"  # only in the piece that holds beta's diff
WRONG = {"verdict": "changes_requested", "summary": "s", "findings": ["[blocking] docs/beta.txt:1 it is wrong"]}


def lines(name, word="line"):
    return "".join(f"{name} {word} {n} {'x' * 40}\n" for n in range(20))


@pytest.fixture
def cut(scene):
    """Staging holds app.py and three files, and the diff is cut into a piece per file or two."""
    scene.on("main", {".cmem-push.json": json.dumps({"base": "staging", "production": "main", "database": {
        "seed": "seed.sql"}, "limits": {"diff_bytes": 2000, "piece_bytes": 1500}})}, "limits")
    scene.repo.git("checkout", "-q", "staging")
    scene.repo.git("merge", "-q", "--no-edit", "main")
    scene.head = scene.on("staging", {name: lines(name) for name in FILES}, "three files")
    scene.push()
    return scene


def asked(fake_jury, since=0):
    return [call["content"] for call in fake_jury.calls("ask_peer")[since:]]


def fix_beta(scene):
    scene.head = scene.on("staging", {"docs/beta.txt": lines("docs/beta.txt", "fixed")}, "fix beta")
    scene.push()


def test_a_second_run_asks_only_about_the_piece_that_changed(run_cli, cut, fake_jury):
    code, answer, err = review(run_cli, cut)
    total = len(asked(fake_jury))
    assert code == 0 and total >= 3 and answer["pieces"] == {"total": total, "asked": total, "carried": 0}, err
    fix_beta(cut)
    code, answer, err = review(run_cli, cut)
    assert code == 0 and answer["outcome"] == "pass", err
    again, = asked(fake_jury, total)
    assert "+docs/beta.txt fixed" in again, "the changed piece is asked again, and no other"
    assert answer["pieces"] == {"total": total, "asked": 1, "carried": total - 1}
    assert f"pieces: 1 asked, {total - 1} carried from an earlier combined review, {total} in all" in err


def test_a_failed_run_still_carries_the_pieces_that_passed(run_cli, cut, fake_jury, fake_gh):
    fake_jury.set(chain=["codex"], peers={"codex": {**APPROVE, "when": {BETA: WRONG}}})
    code, answer, err = review(run_cli, cut)
    total = len(asked(fake_jury))
    assert code == 1 and answer["outcome"] == "fail" and answer["pieces"]["carried"] == 0, err
    fix_beta(cut)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    code, answer, err = review(run_cli, cut)
    assert code == 0 and answer["pieces"] == {"total": total, "asked": 1, "carried": total - 1}, err
    assert "+docs/beta.txt fixed" in asked(fake_jury, total)[0]
    assert "state=success" in posted(fake_gh)[-1] and f"statuses/{cut.head}" in posted(fake_gh)[-1]


def test_a_piece_with_a_blocking_finding_is_asked_again_even_unchanged(run_cli, cut, fake_jury):
    fake_jury.set(chain=["codex"], peers={"codex": {**APPROVE, "when": {BETA: WRONG}}})
    review(run_cli, cut)
    total = len(asked(fake_jury))
    cut.head = cut.on("staging", {"docs/gamma.txt": lines("docs/gamma.txt", "moved")}, "change gamma")
    cut.push()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    code, answer, err = review(run_cli, cut)
    assert code == 0 and answer["pieces"] == {"total": total, "asked": 2, "carried": total - 2}, err
    assert sorted(BETA in one for one in asked(fake_jury, total)) == [False, True]


def test_force_asks_about_every_piece_again(run_cli, cut, fake_jury):
    review(run_cli, cut)
    total = len(asked(fake_jury))
    fix_beta(cut)
    code, answer, err = review(run_cli, cut, "--force")
    assert code == 0 and answer["pieces"] == {"total": total, "asked": total, "carried": 0}, err
    assert len(asked(fake_jury, total)) == total and "(--force carries none)" in err


def test_a_blocked_run_carries_nothing(run_cli, cut, fake_jury, fake_gh):
    fake_jury.set(chain=["codex"], peers={"codex": {**APPROVE, "when": {BETA: {"fail": "codex timed out"}}}})
    code, _, err = review(run_cli, cut)
    assert code == 3 and posted(fake_gh) == [], err
    assert len(asked(fake_jury)) > 1, "other pieces were reviewed and scored before the run was blocked"
    assert "piece_passes" not in ledger.last("preflight")["detail"], "a blocked run keeps no pass"
    fix_beta(cut)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    code, answer, err = review(run_cli, cut)
    assert code == 0 and answer["pieces"]["carried"] == 0 and answer["pieces"]["asked"] == answer["pieces"]["total"]


def test_force_goes_only_with_review(run_cli, scene):
    code, _, err = run_cli("preflight", "--force", "--repo", scene.path)
    assert code == 2 and "--force goes with --review" in err
