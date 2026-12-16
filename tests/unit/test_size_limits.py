"""The repo's own limits for the push guard are a file other tools read: keep it readable."""
import re
from pathlib import Path

LIMITS = Path(__file__).resolve().parents[2] / ".github" / "pr-guard.env"
LINE = re.compile(r"^PR_GUARD_((?:WARN|MAX)_(?:LINES|TEST_LINES|DOC_LINES|FILES)|MAX_BYTES|NEW_REPO_COMMITS)=(\d+)$")


def settings() -> dict[str, int]:
    found = {}
    for line in LIMITS.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            match = LINE.match(line)
            assert match, f"the guard would ignore this line: {line!r}"
            found[match.group(1)] = int(match.group(2))
    return found


def test_every_line_is_one_the_guard_reads():
    assert settings()["MAX_BYTES"] == 75_000


def test_the_file_cap_is_not_set_over_the_guards_own():
    assert settings()["MAX_FILES"] <= 50


def test_each_warning_comes_before_its_limit():
    found = settings()
    for name in ("LINES", "TEST_LINES", "FILES"):
        assert found[f"WARN_{name}"] < found[f"MAX_{name}"]
