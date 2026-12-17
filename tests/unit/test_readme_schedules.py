"""The README's table gives the times the scheduled workflows really start at."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("name, said", [("to-staging.yml", "hourly at minute {minute}"),
                                        ("staging-to-production.yml", "every 24 hours at {hour:0>2}:{minute:0>2} UTC")])
def test_the_table_says_when_each_schedule_starts(name, said):
    workflow = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
    (minute, hour), = re.findall(r'^    - cron: "(\S+) (\S+) ', workflow, re.M)
    rows = [line for line in (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
            if line.startswith(f"| `.github/workflows/{name}` |")]
    assert len(rows) == 1 and said.format(minute=minute, hour=hour) in rows[0], rows
