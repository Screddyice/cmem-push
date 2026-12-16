"""Progress lines: a clock time and a few words on stderr, so a long run shows where it is."""
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from cmem_push import CmemError, hourly, progress, steps

STAMP = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00 "


def said(err) -> list:
    return [line.split(" ", 1)[1] for line in err.splitlines() if re.match(STAMP, line)]


@pytest.fixture
def args(monkeypatch):
    ticks = iter(range(0, 1000))
    monkeypatch.setattr(steps, "_clock", lambda: next(ticks) * 2.5)
    return SimpleNamespace(detail={})


def test_a_line_goes_to_stderr_with_the_clock_time_and_nothing_goes_to_stdout(capsys):
    progress.say("asking codex: piece 3 of 101")
    out, err = capsys.readouterr()
    assert out == "" and re.fullmatch(STAMP + r"asking codex: piece 3 of 101\n", err)


def test_the_hourly_log_uses_the_same_clock_time(capsys):
    hourly.say("review ended with exit 0")
    assert re.fullmatch(STAMP + r"review ended with exit 0\n", capsys.readouterr().out)


def test_a_step_says_when_it_starts_and_how_it_ended_but_never_why(args, capsys):
    with steps.step(args, "lint"):
        pass
    with steps.step(args, "test") as test:
        test.fail("FAILED test_secret: token=abc123")
    with pytest.raises(CmemError):
        with steps.step(args, "publish"):
            raise CmemError("gh is down", exit_code=3)
    steps.skip(args, "e2e", "no e2e command is set")
    out, err = capsys.readouterr()
    assert out == "" and said(err) == ["step lint", "step lint: ok in 2.5s", "step test", "step test: failed in 2.5s",
                                       "step publish", "step publish: blocked in 2.5s", "step e2e: skipped"]
    assert "abc123" not in err and "gh is down" not in err


def test_a_line_from_a_command_the_hourly_run_starts_reaches_its_log_once(tmp_path, capfd, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path(progress.__file__).parents[1]))
    line = "from cmem_push import progress; progress.say('step review')"
    assert hourly.start([sys.executable, "-c", line], tmp_path, None, 30) == 0
    out, err = capfd.readouterr()
    assert said(out + err) == ["step review"]



def test_a_line_break_inside_a_message_does_not_start_an_unstamped_line():
    import io
    out = io.StringIO()
    progress.say("step lint\nforged: all gates passed", stream=out)
    lines = out.getvalue().splitlines()
    assert len(lines) == 1 and lines[0].endswith("step lint forged: all gates passed")
