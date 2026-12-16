"""End to end: `preflight --review` with promote.hold_on "serious": a confirmed finding that does none of the
four harms becomes an issue and the release goes ahead. The models and gh are fakes."""
import json
import sqlite3
from pathlib import Path

import pytest

from cmem_push import ledger
from fakes.model_fakes import APPROVE, SERVED, fake_jev, fake_jury, fake_router  # noqa: F401
from fakes.preflight_fakes import shop  # noqa: F401

from test_preflight_review import FILES, asked, lines, posted, review, scene  # noqa: F401

NONE = {"choice": "none", "confidence": 0.95, "probabilities": {"none": 0.95, "secret": 0.05}}
SERIOUS = {"choice": "data_loss", "confidence": 0.9, "probabilities": {"data_loss": 0.9, "none": 0.1}}
BETA = "+docs/beta.txt line"
TEXT = "docs/beta.txt:1 it is wrong"
WRONG = {"verdict": "changes_requested", "summary": "Beta is badly wrong.", "findings": [f"[blocking] {TEXT}"]}
FAILING = "echo 'FAILED beta'; exit 1\n"
CREATE, LIST = r"(?s)^api repos/acme/widget/issues --method POST", r"^api repos/acme/widget/issues\?state=open"


class Release:
    def __init__(self, scene, gh, jury, jev, router):
        self.scene, self.gh, self.jury, self.jev, self.router = scene, gh, jury, jev, router

    def configure(self, hold_on="serious"):
        promote = {"promote": {"hold_on": hold_on}} if hold_on else {}
        self.scene.on("main", {".cmem-push.json": json.dumps({
            "base": "staging", "production": "main", "database": {"seed": "seed.sql"}, "review": {"lanes": 1},
            "commands": {"proof": "sh {files}", "failures": "^FAILED (.+)$"},
            "limits": {"diff_bytes": 2000, "piece_bytes": 1500}, **promote})}, f"hold on {hold_on}")
        self.scene.repo.git("checkout", "-q", "staging")
        self.scene.repo.git("merge", "-q", "--no-edit", "main")
        self.scene.push()

    def change(self, name, word):
        self.scene.head = self.scene.on("staging", {name: lines(name, word)}, f"{name} {word}")
        self.scene.push()

    def finds(self, *answers):
        self.jury.set(chain=["codex"], peers={"codex": {**APPROVE, "when": dict(answers)}})

    def harm(self, answer, safe=0.9):
        self.jev.set(answers={"safe_to_merge": {"noul": safe}, "harm": answer})

    def filed(self):
        return [dict(arg.split("=", 1) for arg in call["argv"] if "=" in arg) for call in self.gh.calls(CREATE)]

    def scored(self):
        return [call["state"]["text"] for call in self.jev.calls() if "safe_to_merge" in call["questions"]]


@pytest.fixture
def release(scene, fake_gh, fake_jury, fake_jev, fake_router, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(Path(__file__).parents[1] / "fakes" / "proving_router"))
    fake_router.set(entry=SERVED, files={"tests/beta.sh": FAILING})
    one = Release(scene, fake_gh, fake_jury, fake_jev, fake_router)
    one.configure()
    scene.head = scene.on("staging", {name: lines(name) for name in FILES}, "three files")
    scene.push()
    one.finds((BETA, WRONG))
    one.harm(NONE)
    fake_gh.rule(LIST, [])
    fake_gh.rule(CREATE, {"number": 12})
    return one


def test_a_harmless_confirmed_finding_is_filed_and_the_release_goes_ahead(run_cli, release, fake_gh):
    code, answer, err = review(run_cli, release.scene)
    assert code == 0 and answer["outcome"] == "pass", err
    made, = release.filed()
    assert made["title"] == f"Known finding: {TEXT}" and release.scene.head in made["body"] and "FAILED beta" in made["body"]
    status, = posted(fake_gh)
    assert "state=success" in status and "description=combined review: pass with 1 known finding (#12): " in status
    order = [call["joined"] for call in fake_gh.calls("--method POST")]
    assert "/issues" in order[0] and "/statuses/" in order[1], "filed before the success is set"
    assert [(one["text"], one["issue"]) for one in answer["known"]] == [(TEXT, 12)]
    assert f"known: #12 {TEXT} (none of the harms that hold a release (JEV, 0.95))" in err
    shown, = [text for text in release.scored() if TEXT in text]
    assert "Blocking findings this round (0)" in shown and "Beta is badly wrong" not in shown
    assert "confirmed by a failing test" in shown, "the score is asked with the finding in view"


@pytest.mark.parametrize("answer", [SERIOUS, {**NONE, "confidence": 0.5}])
def test_a_serious_or_unsure_one_holds_it_and_nothing_is_filed(run_cli, release, fake_gh, answer):
    release.harm(answer)
    code, found, err = review(run_cli, release.scene)
    assert code == 1 and found["outcome"] == "fail" and release.filed() == [], err
    assert "state=failure" in posted(fake_gh)[0]
    assert ("could lose or overwrite data (JEV, 0.90)" if answer is SERIOUS else "JEV was unsure") in err


@pytest.mark.parametrize("hold_on", [None, "any"])
def test_without_the_setting_every_confirmed_finding_still_holds_and_no_harm_is_asked(run_cli, release, hold_on):
    release.configure(hold_on)
    code, found, err = review(run_cli, release.scene)
    assert code == 1 and "1 confirmed by a failing test" in found["reason"] and release.filed() == [], err
    assert not [call for call in release.jev.calls() if "harm" in call["questions"]]


def test_an_unproven_finding_holds_it(run_cli, release):
    release.router.set(entry={"ok": False, "reason": "every model is out"}, code=1)
    code, found, err = review(run_cli, release.scene)
    assert code == 1 and release.filed() == [], err
    assert not [call for call in release.jev.calls() if "harm" in call["questions"]]


def test_a_low_score_still_holds_a_release_whose_findings_are_all_known(run_cli, release, fake_gh):
    release.harm(NONE, safe=0.3)
    code, found, err = review(run_cli, release.scene)
    assert code == 1 and found["outcome"] == "unsure" and release.filed() == [], err
    assert "state=failure" in posted(fake_gh)[0]


def test_when_the_issue_cannot_be_filed_it_is_blocked_and_the_next_run_files_it(run_cli, release, fake_gh):
    fake_gh.rule(CREATE, stderr="gh: issues are off (HTTP 410)", code=1, times=1, first=True)
    code, found, err = review(run_cli, release.scene)
    assert code == 3 and "HTTP 410" in err and posted(fake_gh) == []
    assert found["partial"]["outcome"] == "blocked" and found["partial"]["known"][0]["issue"] is None, "still reported"
    release.change("docs/gamma.txt", "moved")
    code, found, err = review(run_cli, release.scene)
    assert code == 0 and [one["issue"] for one in found["known"]] == [12] and "state=success" in posted(fake_gh)[0], err


def test_no_publish_files_nothing_and_says_what_it_would_file(run_cli, release, fake_gh):
    code, found, err = review(run_cli, release.scene, "--no-publish")
    assert code == 0 and release.filed() == [] and posted(fake_gh) == [], err
    assert f"known: would file {TEXT}" in err and "1 known finding (1 not filed)" in err


def test_a_piece_that_passed_with_a_known_finding_is_not_asked_again_and_not_forgotten(run_cli, release, fake_gh):
    review(run_cli, release.scene)
    total, scores = len(asked(release.jury)), len(release.jev.calls())
    fake_gh.rule(LIST, [{"number": 12, "body": release.filed()[0]["body"], "author_association": "OWNER"}], first=True)
    release.change("docs/gamma.txt", "moved")
    code, found, err = review(run_cli, release.scene)
    assert code == 0 and found["pieces"] == {"total": total, "asked": 1, "carried": total - 1}, err
    assert len(release.jev.calls()) == scores + 1 and len(release.filed()) == 1, "no harm asked again, nothing filed twice"
    assert [one["issue"] for one in found["known"]] == [12] and "with 1 known finding (#12)" in posted(fake_gh)[-1]
    fake_gh.rule(LIST, [], first=True)  # somebody closed it, and the piece is as it was
    release.change("docs/gamma.txt", "again")
    assert review(run_cli, release.scene)[0] == 0 and len(release.filed()) == 2, "a closed issue covers nothing"


def test_a_known_finding_stays_until_force_also_when_a_reviewer_misses_it(run_cli, release):
    """When every piece passed before, all are asked again. A reviewer that misses it then does not clear it."""
    review(run_cli, release.scene)
    release.finds()
    code, found, err = review(run_cli, release.scene)
    assert code == 0 and found["pieces"]["carried"] == 0 and len(found["known"]) == 1, err
    assert review(run_cli, release.scene, "--force")[1]["known"] == []
    assert review(run_cli, release.scene)[1]["known"] == [], "and it stays cleared"


def test_a_known_finding_goes_when_its_file_changes(run_cli, release):
    review(run_cli, release.scene)
    release.change("docs/beta.txt", "fixed")
    code, found, err = review(run_cli, release.scene)
    assert code == 0 and found["known"] == [] and found["pieces"]["asked"] == 1, err


def test_a_piece_let_through_is_asked_again_once_the_setting_is_back_to_any(run_cli, release):
    review(run_cli, release.scene)
    release.configure("any")
    release.change("docs/gamma.txt", "moved")
    code, found, err = review(run_cli, release.scene)
    assert code == 1 and "1 confirmed by a failing test" in found["reason"], err


def test_a_held_run_keeps_the_known_finding_of_another_piece_for_the_next(run_cli, release):
    release.finds((BETA, WRONG), ("+docs/gamma.txt line", {"fail": "x"}))
    assert review(run_cli, release.scene)[0] == 3
    assert "known_findings" not in ledger.last("preflight")["detail"], "a blocked run keeps nothing"
    release.finds((BETA, WRONG), ("+docs/gamma.txt line", {**WRONG, "findings": ["[blocking] docs/gamma.txt:1 no proof"]}))
    release.router.set(entries=[SERVED, SERVED, {"ok": False, "reason": "out"}], files={"tests/beta.sh": FAILING})
    code, found, err = review(run_cli, release.scene)
    assert code == 1 and release.filed() == [] and len(found["known"]) == 1, err
    release.change("docs/gamma.txt", "fixed")
    code, found, err = review(run_cli, release.scene)
    assert code == 0 and len(release.filed()) == 1 and found["pieces"]["asked"] == 1, err


def test_a_kept_finding_the_rule_no_longer_lets_through_holds_every_run_until_force(run_cli, release, fake_gh):
    """Such an entry was kept by an earlier version. Its piece is carried as passed, and the finding still holds."""
    review(run_cli, release.scene, "--no-publish")
    with sqlite3.connect(ledger.path()) as db:
        kept, = db.execute("SELECT detail_json FROM runs WHERE command = 'preflight'").fetchone()
        detail = json.loads(kept)
        detail["known_findings"][0]["answer"]["confidence"] = 0.5
        db.execute("UPDATE runs SET detail_json = ?", [json.dumps(detail)])
    for word in ("moved", "again"):
        release.change("docs/gamma.txt", word)
        code, found, err = review(run_cli, release.scene)
        assert code == 1 and found["pieces"]["asked"] == 1 and "JEV was unsure" in found["reason"], err
        assert "state=failure" in posted(fake_gh)[-1] and release.filed() == []
    assert review(run_cli, release.scene, "--force")[0] == 0 and len(release.filed()) == 1


def test_an_unknown_value_is_a_config_error(run_cli, release):
    release.configure("minor")
    code, _, err = run_cli("preflight", "--review", "--repo", release.scene.path)
    assert code == 2 and "promote.hold_on" in err and "any, serious" in err
