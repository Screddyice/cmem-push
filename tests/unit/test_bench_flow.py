from datetime import datetime, timedelta, timezone

from cmem_push import benchflow

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def hours(count: float) -> datetime:
    return T0 + timedelta(hours=count)


def run(command="stage", outcome="ok", **detail):
    return {"command": command, "outcome": outcome, "detail": detail}


def test_opened_to_staged_and_staged_to_promoted_are_measured_per_pr():
    opened = {1: hours(0), 2: hours(10), 3: hours(20), 9: hours(0)}
    landed = {1: hours(2), 2: hours(16), 3: hours(30), 4: hours(31)}
    found = benchflow.flow(opened, landed, promotions=[hours(24), hours(1)])
    assert found["opened_to_staged"] == {"prs": 3, "median_hours": 6.0, "p90_hours": 10.0}
    assert found["staged_to_promoted"] == {"prs": 2, "median_hours": 15.0, "p90_hours": 22.0}
    assert found["not_promoted"] == 2 and found["opened_unknown"] == 1


def test_a_pr_staged_before_it_was_opened_is_left_out_and_counted():
    found = benchflow.flow({1: hours(5)}, {1: hours(2)}, [])
    assert found["opened_to_staged"] == {"prs": 0, "median_hours": None, "p90_hours": None}
    assert found["opened_unknown"] == 1 and found["not_promoted"] == 1
    empty = benchflow.flow({}, {}, [])
    assert empty["staged_to_promoted"] == {"prs": 0, "median_hours": None, "p90_hours": None}


def test_scheduled_runs_are_counted_per_command_with_those_that_had_nothing_to_do():
    runs = [run(scheduled=True, nothing_to_do=True) for _ in range(17)] + [run(scheduled=True) for _ in range(3)]
    runs += [run(scheduled=False), run(), run("promote", scheduled=True, nothing_to_do=True), run("pr"), run("pr")]
    found = benchflow.scheduled(runs)
    assert found == {"promote": {"scheduled": 1, "nothing_to_do": 1, "share": 1.0, "trigger_unknown": 0, "enough": False},
                     "stage": {"scheduled": 20, "nothing_to_do": 17, "share": 0.85, "trigger_unknown": 1, "enough": True}}
    assert [flag["text"] for flag in benchflow.flags(found)] == [
        "runs too often: stage had nothing to do in 17 of 20 scheduled runs (85%)"]
    assert benchflow.scheduled([run("pr")]) == {}


def test_eighty_percent_is_not_over_eighty_and_nineteen_runs_are_not_enough():
    at_the_line = [run(scheduled=True, nothing_to_do=True) for _ in range(16)] + [run(scheduled=True) for _ in range(4)]
    assert benchflow.flags(benchflow.scheduled(at_the_line)) == []
    few = [run(scheduled=True, nothing_to_do=True) for _ in range(19)]
    assert benchflow.flags(benchflow.scheduled(few)) == []


def test_a_promotion_is_an_ok_promote_run_that_had_something_to_promote():
    runs = [{**run("promote"), "started_at": "2026-12-01T13:00:00+00:00"},
            {**run("promote", nothing_to_do=True), "started_at": "2026-12-02T13:00:00+00:00"},
            {**run("promote", "blocked"), "started_at": "2026-12-03T13:00:00+00:00"},
            {**run("promote", dry_run=True), "started_at": "2026-12-04T13:00:00+00:00"},
            {**run("stage"), "started_at": "2026-12-05T13:00:00+00:00"}]
    assert benchflow.promotions(runs) == [hours(1)]


def test_first_seen_takes_the_earliest_record_of_each_pr():
    rows = [{"pr": 1, "created_at": "2026-12-01T14:00:00+00:00"}, {"pr": 1, "created_at": "2026-12-01T12:00:00+00:00"},
            {"pr": 2, "created_at": "2026-12-01T13:00:00+00:00"}]
    assert benchflow.first_seen(rows) == {1: hours(0), 2: hours(1)}
