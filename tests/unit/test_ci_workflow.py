"""CI has to finish the whole suite: a job cut off at its time limit is a red check on a good commit."""
import re
from pathlib import Path

import pytest

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


def _job(text: str, name: str) -> str:
    """The text of one job, up to the next one, so another job's settings never stand in for its own."""
    body = text.split("\njobs:\n", 1)[1]
    return re.split(r"^  (?=[\w-]+:)", body, flags=re.M)[1:][[*re.findall(r"^  ([\w-]+):", body, re.M)].index(name)]


def _limit(job: str) -> int | None:
    found = re.search(r"^    timeout-minutes:\s*(\d+)\b", job, re.M)
    return int(found.group(1)) if found else None


def test_the_test_job_has_room_for_its_part_of_the_suite():
    limit = _limit(_job(CI.read_text(), "test"))
    assert limit, "the test job needs a time limit, or a hung test runs for six hours"
    assert 10 <= limit <= 20, "a part takes about 4 minutes; leave room, but stop a hung one"


@pytest.mark.parametrize("lint, test", ((25, None), (5, 20), (None, 15)))
def test_the_time_limit_read_is_the_test_jobs_own(lint, test):
    """A limit on a job before or after it says nothing about the one that runs the tests."""
    def job(name, limit):
        return f"  {name}:\n    runs-on: ubuntu-latest\n" + (f"    timeout-minutes: {limit}\n" if limit else "")
    jobs = [job("lint", lint), "  # the tests\n\n", job("test", test), job("docs", 7)]
    assert _limit(_job("name: ci\n\njobs:\n" + "".join(jobs), "test")) == test


def test_every_part_runs_and_the_job_names_say_which():
    text = _job(CI.read_text(), "test")
    parts = re.search(r"^\s*part: \[([\d, ]+)\]\s*$", text, re.M)
    assert parts, "the matrix lists the parts"
    numbers = [int(number) for number in parts.group(1).split(",")]
    n = len(numbers)
    assert numbers == list(range(1, n + 1)) and n >= 2
    assert f"python tests/ci_parts.py ${{{{ matrix.part }}}} {n})" in text, "the script splits into as many parts"
    assert f"name: test (${{{{ matrix.python }}}}, ${{{{ matrix.part }}}} of {n})" in text
    assert "fail-fast: false" in text and "ubuntu-latest" in text
