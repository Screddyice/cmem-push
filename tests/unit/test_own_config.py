"""This repo's own .cmem-push.json: the settings the tool runs itself with."""
import json
from pathlib import Path

from cmem_push import calibration, config

OWN = json.loads((Path(__file__).resolve().parents[2] / config.FILE).read_text(encoding="utf-8"))


def test_ci_is_trusted_for_its_own_statuses_so_the_daily_promotion_can_run():
    assert OWN["stage"]["ci_account"] == "github-actions[bot]"


def test_the_pass_mark_compares_a_measured_probability():
    points = OWN["review"]["calibration"]
    assert points and calibration.check(points) is None
    marks = {"threshold": OWN["review"].get("threshold", config.DEFAULTS["review"]["threshold"]), "calibration": points}
    assert calibration.passes(marks, 0.62), "a score like a clean approval's passes"
    assert not calibration.passes(marks, 0.03), "a score like a blocked change's gets another review"


def test_a_proof_runs_only_the_test_files_it_added():
    assert OWN["commands"]["proof"] == "python3 -m pytest -q {files}"
