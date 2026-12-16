"""The hourly run's parts: which pull requests need work, the time limits and the log."""
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from cmem_push import config, hourly, records

SLUG, HEAD = "acme/widget", "a" * 40


def pull(**more):
    return {"number": 4, "isDraft": False, "isCrossRepository": False, "headRefOid": HEAD, "mergeable": "MERGEABLE", **more}


@pytest.fixture
def cfg(git_repo):
    return config.load(git_repo.path)


def test_a_clean_pull_request_needs_nothing(cfg):
    assert hourly.needs(SLUG, cfg, pull()) == ""
    assert hourly.needs(SLUG, cfg, pull(mergeable="UNKNOWN")) == "", "the next run asks again"


def test_open_blocking_findings_need_work_and_minor_ones_do_not(cfg):
    records.add_review(SLUG, 4, HEAD, "devin", findings=["[minor] a typo"])
    assert hourly.needs(SLUG, cfg, pull()) == ""
    records.add_review(SLUG, 4, HEAD, "devin", findings=["[blocking] deletes by name"])
    assert "blocking" in hourly.needs(SLUG, cfg, pull())


def test_a_finish_verdict_on_this_head_needs_work(cfg):
    records.add_pr_action(SLUG, 4, HEAD, "triaged", verdict="REWORK", note="a gap")
    assert "triage" in hourly.needs(SLUG, cfg, pull())
    assert hourly.needs(SLUG, cfg, pull(headRefOid="b" * 40)) == ""
    records.add_pr_action(SLUG, 4, HEAD, "triaged", verdict="MERGE")
    assert hourly.needs(SLUG, cfg, pull()) == ""


def test_generated_files_need_work_and_are_asked_for_only_when_the_repo_names_some(cfg, fake_gh):
    assert hourly.needs(SLUG, cfg, pull()) == "" and fake_gh.calls() == []
    cfg["paths"]["generated"] = ["dist/**"]
    fake_gh.rule(r"^pr view 4 ", {"files": [{"path": "dist/app.js"}]}, times=1)
    fake_gh.rule(r"^pr view 4 ", {"files": [{"path": "src/app.js"}]})
    assert "generated" in hourly.needs(SLUG, cfg, pull())
    assert hourly.needs(SLUG, cfg, pull()) == ""


@pytest.mark.parametrize("action", hourly.LEFT_ALONE)
def test_one_left_for_a_person_is_left_until_its_head_moves(cfg, action):
    records.add_pr_action(SLUG, 4, HEAD, action)
    assert hourly.needs(SLUG, cfg, pull(mergeable="CONFLICTING")) == ""
    assert hourly.needs(SLUG, cfg, pull(mergeable="CONFLICTING", headRefOid="b" * 40))


WAITS = """
import sys, time
try:
    open(sys.argv[1] + ".ready", "w").write("ready")
    time.sleep(60)
except KeyboardInterrupt:
    open(sys.argv[1], "w").write("told")
"""


def counted_from_ready(monkeypatch, ready):
    """hourly.start counts a command's limit from when the command wrote ready, not from when it was started,
    so a slow start on a busy machine cannot use up the limit before the command can be told to stop."""
    class Popen(subprocess.Popen):
        def wait(self, timeout=None):
            if WAITS in self.args:
                end = time.monotonic() + 300  # only so a broken build cannot hang the suite
                while not ready.exists():
                    assert self.poll() is None and time.monotonic() < end, "the command never said it was ready"
                    time.sleep(0.01)
            return super().wait(timeout)
    monkeypatch.setattr(hourly, "subprocess", SimpleNamespace(
        Popen=Popen, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired))


def test_a_command_over_its_limit_is_told_to_stop_and_is_not_a_pass(tmp_path, capsys, monkeypatch):
    told = tmp_path / "told"
    counted_from_ready(monkeypatch, tmp_path / "told.ready")
    with hourly.lock(SLUG) as held:
        assert hourly.start([sys.executable, "-c", WAITS, str(told)], tmp_path, held, limit=0.5) is None
        assert hourly.start([sys.executable, "-c", "raise SystemExit(1)"], tmp_path, held, limit=20) == 1
        assert hourly.start([str(tmp_path / "missing")], tmp_path, held, limit=20) == 3
        killed = "import os; os.kill(os.getpid(), 9)"
        assert hourly.start([sys.executable, "-c", killed], tmp_path, held, limit=20) == 3, "it did not finish"
    assert told.read_text() == "told", "it got the chance to stop its own models and record the run"


def test_a_command_can_be_told_to_stop_when_the_run_itself_ignores_ctrl_c(tmp_path, monkeypatch):
    """A run started in the background (nohup, a shell's &) is made to ignore Ctrl-C, and a command it starts
    would inherit that: it could never be told to stop, only killed once its grace was over."""
    told = tmp_path / "told"
    counted_from_ready(monkeypatch, tmp_path / "told.ready")
    monkeypatch.setattr(hourly, "GRACE", 60)
    was = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        began = time.monotonic()
        with hourly.lock(SLUG) as held:
            assert hourly.start([sys.executable, "-c", WAITS, str(told)], tmp_path, held, limit=0.5) is None
    finally:
        signal.signal(signal.SIGINT, was)
    assert told.read_text() == "told" and time.monotonic() - began < 55, "it was told, not left to be killed"


def test_one_that_does_not_listen_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(hourly, "GRACE", 0.5)
    deaf = "import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(60)"
    with hourly.lock(SLUG) as held:
        assert hourly.start([sys.executable, "-c", deaf], tmp_path, held, limit=1) is None


def test_a_resolve_that_ran_out_of_time_is_not_tried_again_on_that_head(cfg, monkeypatch, fake_gh):
    fake_gh.rule(r"^pr list", [pull(mergeable="CONFLICTING")])
    monkeypatch.setattr(hourly, "start", lambda *args, **more: None)
    assert hourly.resolve(SLUG, cfg, held=None) == 3
    last = records.last_pr_action(SLUG, 4)
    assert last["action"] == "blocked" and last["sha"] == HEAD and "time" in last["note"]


def test_resolve_starts_nothing_new_once_its_hour_is_up(cfg, monkeypatch, fake_gh, capsys):
    fake_gh.rule(r"^pr list", [pull(mergeable="CONFLICTING"), pull(number=5, mergeable="CONFLICTING")])
    clock, started = [0], []

    def start(cmd, *args, **more):
        clock[0] += hourly.RESOLVE_SECONDS
        started.append(cmd)
        return 0
    monkeypatch.setattr(hourly, "start", start)
    monkeypatch.setattr(hourly, "now", lambda: clock[0])
    assert hourly.resolve(SLUG, cfg, held=None) == 0 and len(started) == 1
    assert "#5 is left for the next run" in capsys.readouterr().out


def test_the_log_is_cut_when_it_is_long(monkeypatch):
    log = hourly.log_file(SLUG)
    log.parent.mkdir(parents=True)
    log.write_text("old\n" * 10)
    hourly.trim(log, most=100)
    assert log.read_text() == "old\n" * 10
    hourly.trim(log, most=20)
    assert log.read_text() == "" and log.with_name(log.name + ".1").read_text() == "old\n" * 10


@pytest.mark.parametrize("slug", ("acme/..", "../x", "acme/a b", "acme", "a/b/c", "acme/a\nb", ""))
def test_a_repo_name_that_is_not_a_plain_one_never_becomes_a_file_name(slug):
    with pytest.raises(hourly.CmemError) as stop:
        hourly.label(slug)
    assert stop.value.exit_code == 2


def test_the_label_holds_the_repo_and_ignores_case():
    assert hourly.label("Acme/Widget.js") == "cmem-push.review.acme.widget.js"
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL, "importing it changes nothing"


def test_the_hourly_resolve_picks_the_pull_requests_resolve_own_would(cfg, monkeypatch, fake_gh):
    from cmem_push import opening
    part = {"isDraft": True, "headRefName": "feat/big-part-2", "body": f"{opening.START}\n{opening.END}"}
    fake_gh.rule(r"^pr list", [pull(number=n, mergeable="CONFLICTING", **over) for n, over in (
        (4, {}), (5, {"isCrossRepository": True}), (6, {"isDraft": True}), (7, part))])
    started = []
    monkeypatch.setattr(hourly, "start", lambda cmd, *args, **more: started.append(cmd[cmd.index("--pr") + 1]) or 0)
    assert hourly.resolve(SLUG, cfg, held=None) == 0 and started == ["4", "7"]
    argv = fake_gh.calls()[0]["argv"]
    assert {"headRefName", "body", "isDraft", "isCrossRepository"} <= set(argv[argv.index("--json") + 1].split(","))
