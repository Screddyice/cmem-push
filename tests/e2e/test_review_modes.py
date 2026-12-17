"""End to end: `cmem-push review` in advisory mode, on a diff with a secret, on a contributor's PR, and with lessons."""
import json
import os
import re
import sys
from pathlib import Path

from cmem_push import records
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401

SAFE = {"safe_to_merge": {"noul": 0.93}}
KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def review(run_cli, scene, *more, repo=None):
    code, out, err = run_cli("review", "7", "--repo", repo or scene.repo.path, "--json", *more)
    return code, json.loads(out), err


def test_advisory_mode_reviews_and_records_but_posts_nothing(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    scene.gh.rule(r"^api repos/acme/widget/collaborators/octo/permission", {"permission": "read"}, first=True)
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["mode"], data["published"]) == (1, "fail", "advisory", False), err
    assert scene.statuses() == [] and scene.comments() == [] and len(records.reviews("acme/widget", 7)) == 1
    assert "nothing was posted (advisory mode: octo cannot write to acme/widget)" in err
    assert data["notes"] == ["No status was set (advisory mode: octo cannot write to acme/widget)."]


def test_advisory_mode_with_comment_posts_the_report_as_one_comment_and_no_status(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    scene.gh.rule(r"^api repos/acme/widget/collaborators/octo/permission", {"permission": "triage"}, first=True)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene, "--comment")
    assert (code, data["published"]) == (0, False) and scene.statuses() == [], err
    body, = scene.comments()
    assert body.startswith("## cmem-push review: passed") and "No status was set (advisory mode" in body
    assert "no status was set (advisory mode: octo cannot write to acme/widget); the report was posted as one comment" in err


def test_a_permission_that_cannot_be_read_is_blocked_before_anything_is_asked(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    scene.gh.rule(r"^api repos/acme/widget/collaborators/octo/permission", stderr="HTTP 500", code=1, first=True)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    code, data, err = review(run_cli, scene)
    assert code == 3 and fake_jury.calls() == [] and scene.statuses() == [], err


def test_a_diff_that_matches_a_secret_pattern_fails_and_reaches_no_model(run_cli, scene, fake_jury, fake_jev):
    scene.head("settings.py", f"TOKEN = '{KEY}'\n")
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["rounds"]) == (1, "fail", []), err
    assert data["reason"] == ("the diff matches a secret pattern (settings.py:1), so it was sent to no reviewer and "
                              "no scorer")
    assert fake_jury.calls() == [] and fake_jev.calls() == []
    status, = scene.statuses()
    assert status["state"] == "failure" and "secret pattern (settings.py:1)" in status["description"]
    assert KEY not in json.dumps(data) and KEY not in err and KEY not in "".join(scene.comments())
    assert scene.comments()[0].startswith("## cmem-push review: failed") and len(scene.comments()) == 1


def test_a_contributors_head_that_is_not_here_is_fetched_from_the_pull_ref(run_cli, scene, fake_jury, fake_jev, tmp_path):
    scene.repo.commit("app.py", "print('theirs')\n")
    scene.repo.git("push", "-q", "origin", "HEAD:refs/pull/7/head")
    sha = scene.at(push=False, headRefName="their-branch", isCrossRepository=True)
    other = tmp_path / "other"
    scene.repo.git("clone", "-q", scene.repo.origin, other)
    scene.repo.git("remote", "set-url", "origin", scene.repo.url, cwd=other)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene, repo=other)
    assert (code, data["sha"], data["outcome"]) == (0, sha, "pass"), err
    assert "+print('theirs')" in fake_jury.calls("ask_peer")[0]["content"]


def test_a_head_that_cannot_be_fetched_is_blocked(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    scene.gh.rule(r"^pr view ", {"number": 7, "title": "T", "body": "", "state": "OPEN", "url": "", "baseRefName": "staging",
                                 "headRefName": "gone", "headRefOid": "b" * 40}, first=True)
    scene.gh.rule(rf"commits/{'b' * 40}/statuses", [])
    code, data, err = review(run_cli, scene)
    assert code == 3 and "cannot get the head of PR #7 (bbbbbbbbbbbb) from origin" in data["error"], err
    assert fake_jury.calls() == [] and scene.statuses() == []


def test_a_closed_pr_and_a_pr_that_changes_nothing_are_usage_errors(run_cli, scene, fake_jury, fake_jev):
    scene.head(state="MERGED")
    code, data, err = review(run_cli, scene)
    assert code == 2 and "PR #7 is merged, so there is nothing to review" in data["error"], err
    scene.repo.git("rm", "-q", "app.py")
    scene.repo.git("commit", "-q", "-m", "undo")
    scene.at()
    code, data, err = review(run_cli, scene)
    assert code == 2 and "PR #7 changes nothing against staging" in data["error"], err
    assert fake_jury.calls() == [] and scene.statuses() == []


def test_a_file_no_pull_request_may_change_fails_the_pr_before_any_model_is_asked(run_cli, scene, fake_jury, fake_jev):
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"paths": {
        "forbidden": [{"glob": "CHANGELOG.md", "why": "the release writes it"},
                      {"glob": "secrets/**", "why": "keys"}], "generated": ["dist/"]}}))
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    scene.repo.commit("secrets/a.txt", "one\ntwo\nthree\n")
    scene.repo.git("push", "-q", "origin", "HEAD:refs/heads/staging")
    scene.repo.git("mv", "secrets/a.txt", "a.txt")  # moving one away changes it too
    scene.repo.commit("dist/app.js", "built\n")
    scene.head("CHANGELOG.md", "mine\n")
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["rounds"]) == (1, "fail", []), err
    assert data["reason"] == ("no model was asked: forbidden path (paths.forbidden): CHANGELOG.md matches CHANGELOG.md: the "
                              "release writes it; forbidden path (paths.forbidden): secrets/a.txt matches secrets/**: keys")
    assert fake_jury.calls() == [] and fake_jev.calls() == []
    status, = scene.statuses()
    assert status["state"] == "failure" and "(paths.forbidden): CHANGELOG.md" in status["description"]
    assert len(scene.comments()) == 1, "and no hosted review is asked for"
    code, data, err = review(run_cli, scene, "--force")
    assert (code, fake_jury.calls()) == (1, []), "--force does not get round it"


def test_a_review_gets_lessons_from_this_repos_project_only(run_cli, scene, fake_jury, fake_jev, tmp_path, monkeypatch):
    said = tmp_path / "lessons.json"
    said.write_text(json.dumps({"mem": {"rows": [
        {"id": 7, "title": "the queue drops rows when full", "project": "widget", "type": "bugfix"},
        {"id": 8, "title": "client work", "project": "client-x", "type": "bugfix"}]}}))
    monkeypatch.setenv("CMEM_PUSH_FAKE_LESSONS_STATE", str(said))
    monkeypatch.setenv("CMEM_PUSH_LESSONS_MEM", f"{sys.executable} {Path(__file__).parents[1] / 'fakes' / 'lessons_mcp'} mem")
    scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene)
    assert (code, [item["id"] for item in data["lessons"]["items"]]) == (0, ["claude-mem:7"]), err
    sent = fake_jury.calls("ask_peer")[0]["content"]
    assert "the queue drops rows when full" in sent and "client work" not in sent


def test_a_private_word_gets_out_by_no_way_a_review_has(run_cli, scene, fake_jury, fake_jev, sandbox, tmp_path, monkeypatch):
    said, fake = tmp_path / "lessons.json", Path(__file__).parents[1] / "fakes" / "lessons_mcp"
    said.write_text(json.dumps({
        "corpus": {"rows": [{"id": 1, "text": "Zephyr Corp wants this"}, {"id": 2, "text": "cap the retries"}]},
        "mem": {"mode": "is_error", "text": f"no table for zephyr-corp in {Path.home()}/data"}}))
    monkeypatch.setenv("CMEM_PUSH_FAKE_LESSONS_STATE", str(said))
    monkeypatch.setenv("CMEM_PUSH_LESSONS_PRIVATE", "zephyrcorp")
    monkeypatch.setenv("CMEM_PUSH_LESSONS_CORPUS", f"{sys.executable} {fake} corpus")
    monkeypatch.setenv("CMEM_PUSH_LESSONS_MEM", f"{sys.executable} {fake} mem")
    scene.head()
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"lesson_projects": ["zephyr-corp", "widget"]}}))
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene)
    assert (code, data["lessons"]["left_out"], len(data["lessons"]["down"])) == (0, 1, 2), err
    kept = [path for path in Path(os.environ["CMEM_PUSH_HOME"]).rglob("*") if path.is_file()]
    assert kept  # the ledger is among them
    ways = {"json": json.dumps(data), "progress": err, "comment": "".join(scene.comments()),
            "status": json.dumps(scene.statuses()), "reviewer": json.dumps(fake_jury.calls()), "scorer": json.dumps(fake_jev.calls()),
            **{str(path): path.read_bytes().decode("latin-1") for path in kept}}
    assert "cap the retries" in ways["reviewer"] and "1 left out" in ways["comment"]
    leaks = [way for way, text in ways.items() if "zephyrcorp" in re.sub(r"[\W_]", "", text).lower()]
    assert leaks == []
