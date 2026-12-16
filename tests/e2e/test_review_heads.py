"""End to end: a second head of the same PR, and `review --dismiss`."""
import json

from cmem_push import records
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401


def review(run_cli, scene, *more):
    code, out, err = run_cli("review", *(more or ("7",)), "--repo", scene.repo.path, "--json")
    return code, json.loads(out), err


def test_a_new_head_checks_the_earlier_findings_and_starts_its_rounds_from_one(run_cli, scene, fake_jury, fake_jev):
    first = scene.head("app.py", "delete(name)\n")
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.3}})
    code, data, err = review(run_cli, scene)
    assert code == 1 and data["earlier"] == [], err
    blocking, minor = (f["id"] for f in data["findings"])
    second = scene.head("app.py", "delete(id, tenant)\n")
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.91}, f"f{blocking}": {"noul": 0.97}, f"f{minor}": {"noul": 0.1}})
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["sha"]) == (0, "pass", second), err
    assert ["(fixed: addressed by" in data["earlier"][0], data["earlier"][1].endswith("(open)")] == [True, True]
    rows = records.reviews("acme/widget", 7)
    assert [(row["sha"], row["round"]) for row in rows] == [(first, 1), (second, 1)]
    assert [f["outcome"] for f in rows[0]["findings"]] == ["fixed", "open"]
    sent = fake_jury.calls("ask_peer")[-1]["content"]
    assert f"- head {first[:7]}, round 1, codex: [blocking] app.py:7 the delete has no tenant filter (fixed" in sent
    scored = [call for call in fake_jev.calls() if "safe_to_merge" in call["questions"]][-1]["state"]["text"]
    assert f"head {first[:7]}, round 1, codex: [minor] app.py:2 unused import (open)" in scored
    assert "### Earlier findings" in scene.comments()[-2] and "earlier findings:" in err


def test_dismiss_marks_one_finding_of_this_repo_with_the_reason(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.3}})
    _, data, _ = review(run_cli, scene)
    ident = data["findings"][0]["id"]
    calls = len(scene.gh.calls())
    code, data, err = review(run_cli, scene, "--dismiss", ident, "the filter is applied by the caller")
    assert code == 0, err
    assert data["dismissed"] == {"id": ident, "pr": 7, "severity": "blocking", "why": "the filter is applied by the caller",
                                 "text": "app.py:7 the delete has no tenant filter"}
    assert f"finding {ident} of PR #7 is dismissed" in err and "review 7 --force" in err
    found = records.reviews("acme/widget", 7)[0]["findings"][0]
    assert (found["outcome"], found["note"]) == ("dismissed", "the filter is applied by the caller")
    assert len(scene.gh.calls()) == calls, "dismissing changes the ledger only"
    other = records.add_findings(records.add_review("other/repo", 1, "c" * 40, "codex", findings=[]), ["[minor] x"])[0]
    for bad, why in ((other, "no finding"), ("999", "no finding"), ("abc", "a finding id is a whole number")):
        code, data, err = review(run_cli, scene, "--dismiss", bad, "why")
        assert code == 2 and why in data["error"], err
    code, data, err = review(run_cli, scene, "--dismiss", ident, "  ")
    assert code == 2 and "say why" in data["error"]
    assert records.reviews("other/repo", 1)[0]["findings"][0]["outcome"] == "open"
