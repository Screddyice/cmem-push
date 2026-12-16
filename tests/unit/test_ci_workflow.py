"""CI has to finish the whole suite: a job cut off at its time limit is a red check on a good commit."""
import re
from pathlib import Path

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


def test_the_test_job_has_room_for_its_part_of_the_suite():
    limit = re.search(r"^\s*timeout-minutes:\s*(\d+)\s*$", CI.read_text(), re.M)
    assert limit, "the test job needs a time limit, or a hung test runs for six hours"
    assert 10 <= int(limit.group(1)) <= 20, "a part takes about 4 minutes; leave room, but stop a hung one"


def test_every_part_runs_and_the_job_names_say_which():
    text = CI.read_text()
    parts = re.search(r"^\s*part: \[([\d, ]+)\]\s*$", text, re.M)
    assert parts, "the matrix lists the parts"
    numbers = [int(number) for number in parts.group(1).split(",")]
    n = len(numbers)
    assert numbers == list(range(1, n + 1)) and n >= 2
    assert f"python tests/ci_parts.py ${{{{ matrix.part }}}} {n})" in text, "the script splits into as many parts"
    assert f"name: test (${{{{ matrix.python }}}}, ${{{{ matrix.part }}}} of {n})" in text
    assert "fail-fast: false" in text and "ubuntu-latest" in text
