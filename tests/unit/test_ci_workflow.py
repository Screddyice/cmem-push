"""CI has to finish the whole suite: a job cut off at its time limit is a red check on a good commit."""
import re
from pathlib import Path

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


def test_the_test_job_has_room_for_the_whole_suite():
    limit = re.search(r"^\s*timeout-minutes:\s*(\d+)\s*$", CI.read_text(), re.M)
    assert limit, "the test job needs a time limit, or a hung test runs for six hours"
    assert 20 <= int(limit.group(1)) <= 30
