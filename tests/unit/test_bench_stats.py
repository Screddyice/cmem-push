from datetime import datetime, timezone

import pytest

from cmem_push import CmemError, benchstats

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def run(command="pr", outcome="ok", seconds=10.0, steps=None, started="2026-12-10T08:00:00+00:00", **detail):
    return {"command": command, "outcome": outcome, "duration_ms": int(seconds * 1000), "started_at": started,
            "sha": "a" * 40, "branch": "feat/x", "detail": {"steps": steps or [], **detail}}


def step(name, seconds=1.0, outcome="ok"):
    return {"name": name, "seconds": seconds, "outcome": outcome}


def test_since_reads_days_hours_and_weeks_and_refuses_anything_else():
    assert benchstats.since("30d", NOW) == datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
    assert benchstats.since("12h", NOW) == datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    assert benchstats.since("2w", NOW) == datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    for bad in ("", "30", "d", "-3d", "0d", "1 month", "3.5d"):
        with pytest.raises(CmemError, match="--since") as stop:
            benchstats.since(bad, NOW)
        assert stop.value.exit_code == 2


def test_window_keeps_the_runs_that_started_at_or_after_the_cut():
    old, new = run(started="2026-11-01T00:00:00+00:00"), run(started="2026-12-01T00:00:00+00:00")
    assert benchstats.window([old, new], benchstats.since("30d", NOW)) == [new]
    with pytest.raises(CmemError, match="started_at") as stop:
        benchstats.window([run(started="yesterday")], NOW)
    assert stop.value.exit_code == 3, "a run that cannot be placed in time is not quietly left out"


def test_each_command_gets_its_runs_outcomes_median_and_ninetieth_percentile():
    runs = [run(seconds=s) for s in range(1, 21)] + [run(outcome="failed", seconds=100), run(outcome="blocked", seconds=3)]
    runs += [run("stage", seconds=4.0), run("stage", seconds=8.0)]
    found = benchstats.commands(runs)
    assert list(found) == ["pr", "stage"]
    assert found["pr"] == {"runs": 22, "outcomes": {"ok": 20, "failed": 1, "blocked": 1}, "median_seconds": 10.5,
                           "p90_seconds": 19.0, "enough": True}
    assert found["stage"] == {"runs": 2, "outcomes": {"ok": 2, "failed": 0, "blocked": 0}, "median_seconds": 6.0,
                              "p90_seconds": 8.0, "enough": False}
    assert benchstats.commands([]) == {}


def test_each_step_says_how_often_it_ran_what_it_caught_and_what_a_catch_cost():
    runs = [run(steps=[step("lint", 2.0), step("test", 40.0)]) for _ in range(18)]
    runs += [run(outcome="failed", steps=[step("lint", 2.0), step("test", 60.0, "failed")]) for _ in range(2)]
    runs += [run(outcome="blocked", steps=[step("lint", 4.0, "blocked")]),
             run(steps=[step("lint", 0.0, "skipped"), step("test", 40.0)]), run("stage", steps=[step("test", 5.0)])]
    found = benchstats.steps(runs)
    assert list(found) == ["pr/lint", "pr/test", "stage/test"], "a step belongs to its command"
    assert found["pr/lint"] == {"ran": 21, "skipped": 1, "failed": 0, "blocked": 1, "median_seconds": 2.0,
                                "seconds": 44.0, "seconds_per_failure": None, "enough": True}
    assert found["pr/test"] == {"ran": 21, "skipped": 0, "failed": 2, "blocked": 0, "median_seconds": 40.0,
                                "seconds": 880.0, "seconds_per_failure": 440.0, "enough": True}
    assert found["stage/test"]["enough"] is False and found["stage/test"]["ran"] == 1


def test_a_run_with_no_steps_or_damaged_steps_is_counted_and_not_guessed_at():
    runs = [run(), {**run(), "detail": {}}, {**run(), "detail": {"steps": "lint"}},
            run(steps=[{"name": "lint"}, "junk", step("test", 3.0)])]
    assert benchstats.steps(runs) == {"pr/test": {"ran": 1, "skipped": 0, "failed": 0, "blocked": 0,
                                                  "median_seconds": 3.0, "seconds": 3.0, "seconds_per_failure": None,
                                                  "enough": False}}
    assert benchstats.unreadable_steps(runs) == 3, "one damaged list and two damaged entries"


def test_a_step_that_never_fails_and_is_slow_is_flagged_with_its_numbers():
    slow = [run(steps=[step("e2e", 45.0), step("lint", 1.0), step("smoke", 90.0)]) for _ in range(20)]
    flags = benchstats.step_flags(benchstats.steps(slow))
    assert [(f["flag"], f["what"]) for f in flags] == [("never fires", "pr/e2e"), ("never fires", "pr/smoke")]
    assert flags[0]["numbers"] == {"ran": 20, "failed": 0, "median_seconds": 45.0}
    assert flags[0]["text"] == "never fires: pr/e2e ran 20 times, failed nothing, median 45.0s"
    assert benchstats.step_flags(benchstats.steps(slow[:19])) == [], "19 runs is not enough to say so"
    caught = slow[:19] + [run(outcome="failed", steps=[step("e2e", 45.0, "failed")])]
    assert [f["what"] for f in benchstats.step_flags(benchstats.steps(caught))] == []
    quick = [run(steps=[step("e2e", 30.0)]) for _ in range(20)]
    assert benchstats.step_flags(benchstats.steps(quick)) == [], "the median has to be over 30 seconds"
