import sqlite3

import pytest

from cmem_push import ledger, records
from cmem_push.ledger import LedgerError

REPO = "acme/widget"
TABLES = {"reviews", "findings", "pr_actions", "resolutions", "baselines", "eval_runs", "eval_results"}


def raw(sql, *params, db=None):
    with sqlite3.connect(db or ledger.path()) as conn:
        return conn.execute(sql, params).fetchall()


def test_the_migration_adds_the_seven_tables_and_keeps_old_runs(tmp_path):
    db, old = tmp_path / "ledger.db", tmp_path / "old"
    old.mkdir()
    (old / "0001_runs.sql").write_text((ledger.MIGRATIONS / "0001_runs.sql").read_text())
    ledger.migrate(db, old)
    ledger.record_run("pr", REPO, "feat", "abc", "2026-01-01T00:00:00+00:00", 5, "ok", db=db)
    assert records.pr_actions(REPO, db=db) == []  # opening it applies 0002
    assert TABLES <= {row[0] for row in raw("SELECT name FROM sqlite_master WHERE type='table'", db=db)}
    assert raw("SELECT command FROM runs", db=db) == [("pr",)]
    assert raw("SELECT name FROM schema_migrations ORDER BY version", db=db) == [("runs",), ("records",)]


def test_a_review_and_its_findings_are_stored_and_read_back(sandbox):
    first = records.add_review(REPO, 7, "a1", "devin", model="m-1", routed_by="jev", seconds=12.5,
                               verdict="changes_requested", score=0.4, cost=0.02,
                               findings=["[blocking] deletes by name", "[minor] typo in the README"])
    second = records.add_review(REPO, 7, "a1", "codex", round=2, error="timed out")
    records.add_review(REPO, 8, "b1", "devin", verdict="approve", score=0.9)
    rows = records.reviews_for(REPO, 7)
    assert [row["id"] for row in rows] == [first, second]
    assert (rows[0]["blocking"], rows[0]["minor"], rows[0]["score"], rows[0]["round"]) == (1, 1, 0.4, 1)
    assert (rows[0]["model"], rows[0]["routed_by"], rows[0]["seconds"], rows[0]["cost"]) == ("m-1", "jev", 12.5, 0.02)
    assert [(f["severity"], f["text"], f["outcome"]) for f in rows[0]["findings"]] == [
        ("blocking", "deletes by name", "open"), ("minor", "typo in the README", "open")]
    assert (rows[1]["error"], rows[1]["score"], rows[1]["findings"], rows[1]["run_id"]) == ("timed out", None, [], None)
    assert rows[0]["created_at"].endswith("+00:00")
    assert [row["pr"] for row in records.reviews(REPO)] == [7, 7, 8]
    assert records.reviews_for(REPO, 99) == [] and records.reviews("acme/other") == []


def test_findings_come_as_text_pairs_or_objects_and_change_outcome(sandbox):
    review = records.add_review(REPO, 7, "a1", "devin")
    ids = records.add_findings(review, ["[Blocking]  loses rows", ("MINOR", "naming"),
                                        {"severity": "Minor", "text": "long line"}])
    assert len(ids) == 3
    records.set_finding_outcome(ids[0], "fixed", "fixed in b2")
    records.set_finding_outcome(ids[1], "dismissed", "style only")
    left = records.open_findings(REPO, 7)
    assert [(f["id"], f["text"], f["severity"]) for f in left] == [(ids[2], "long line", "minor")]
    assert (left[0]["sha"], left[0]["reviewer"], left[0]["round"], left[0]["review_id"]) == ("a1", "devin", 1, review)
    done = records.reviews_for(REPO, 7)[0]["findings"]
    assert [(f["outcome"], f["note"]) for f in done[:2]] == [("fixed", "fixed in b2"), ("dismissed", "style only")]
    assert records.open_findings(REPO, 8) == []


@pytest.mark.parametrize("call, named", [
    (lambda: records.add_findings(1, ["no severity here"]), "[blocking] or [minor]"),
    (lambda: records.add_findings(1, [("major", "x")]), "severity"),
    (lambda: records.add_findings(1, ["[minor]   "]), "empty"),
    (lambda: records.add_findings(99, ["[minor] x"]), "no review 99"),
    (lambda: records.add_findings(99, []), "no review 99"),
    (lambda: records.add_findings(True, ["[minor] x"]), "review_id must be a whole number"),
    (lambda: records.set_finding_outcome(True, "fixed"), "finding_id must be a whole number"),
    (lambda: records.set_finding_outcome(1, "resolved"), "outcome"),
    (lambda: records.set_finding_outcome(99, "fixed"), "no finding 99"),
    (lambda: records.add_pr_action(REPO, 7, "a1", "merged"), "action"),
    (lambda: records.add_pr_action(REPO, 7, "a1", "triaged", confidence=1.5), "cannot record the PR action"),
    (lambda: records.add_pr_action(REPO, "seven", "a1", "triaged"), "PR number"),
    (lambda: records.add_pr_action(REPO, True, "a1", "triaged"), "PR number"),  # true is not PR 1
    (lambda: records.reviews(REPO, "7"), "PR number"),
    (lambda: records.add_pr_action(REPO, 7, "a1", "landed", run_id=99), "cannot record the PR action"),
    (lambda: records.add_review(REPO, 7, "a1", "devin", score=2), "cannot record the review"),
    (lambda: records.add_review(REPO, 7, "a1", ""), "cannot record the review"),
    (lambda: records.add_resolution(REPO, 7, "a1", "rebase"), "kind"),
    (lambda: records.add_resolution(REPO, None, "a1", "merge"), "PR number"),
    (lambda: records.add_resolution(REPO, 7, "a1", "merge", attempt=1.5), "attempt must be a whole number"),
    (lambda: records.add_resolution(REPO, 7, "a1", "merge", seconds="fast"), "seconds must be a number"),
    (lambda: records.add_resolution(REPO, 7, "a1", "merge", run_id=True), "run_id must be a whole number"),
    (lambda: records.add_resolution(REPO, 7, "a1", "merge", verified="no"), "verified must be true or false"),
    (lambda: records.add_eval_result(1, "c1", "defect", "devin", caught=1), "caught must be true or false"),
    (lambda: records.put_baseline(REPO, "a1", "t", [], "fast"), "seconds must be a number"),
    (lambda: records.put_baseline(REPO, "a1", "t", None, 1), "list of test names"),
    (lambda: records.start_eval_run("review", 1.5, ["devin"]), "cases must be a whole number"),
    (lambda: records.start_eval_run("review", "24", ["devin"]), "cases must be"),
    (lambda: records.start_eval_run("review", 1, "devin,"), "reviewer name is empty"),
    (lambda: records.add_eval_result(1, "c1", "defect", "devin", noise=0.5), "noise must be a whole number"),
    (lambda: records.finish_eval_run(1, "free"), "jev_cost must be a number"),
    (lambda: records.start_eval_run("", 1, ["devin"]), "cannot start the eval run"),
    (lambda: records.add_eval_result(99, "c1", "defect", "devin"), "cannot record the eval result"),
    (lambda: records.finish_eval_run(99, 0.1), "no eval run 99"),
    (lambda: records.add_review(REPO, 7, "a1", "devin", seconds="fast"), "seconds must be a number"),
    (lambda: records.add_review(REPO, 7, "a1", "devin", score=float("nan")), "score must be a number"),
    (lambda: records.add_review(REPO, 7, "a1", "devin", round=True), "round must be a whole number"),
    (lambda: records.add_review(REPO, 7, "a1", "devin", round=1.5), "round must be a whole number"),
    (lambda: records.add_review(REPO, 7, "a1", "devin", blocking=0.5), "blocking must be a whole number"),
    (lambda: records.add_pr_action(REPO, 7, "a1", "triaged", confidence="sure"), "confidence must be a number"),
])
def test_a_bad_value_is_refused_by_name_and_nothing_is_written(sandbox, call, named):
    review = records.add_review(REPO, 7, "a1", "devin", findings=["[minor] one"])
    assert review == 1
    with pytest.raises(LedgerError) as caught:
        call()
    assert named in str(caught.value) and caught.value.exit_code == 3
    assert raw("SELECT count(*) FROM findings") == [(1,)] and raw("SELECT outcome FROM findings") == [("open",)]
    assert raw("SELECT count(*) FROM reviews") == [(1,)]
    for table in TABLES - {"reviews", "findings"}:
        assert raw(f"SELECT count(*) FROM {table}") == [(0,)], table


def test_findings_added_later_are_counted_on_their_review(sandbox):
    review = records.add_review(REPO, 7, "a1", "devin", findings=["[blocking] loses rows"])
    counted = records.add_review(REPO, 7, "a1", "codex", round=2, blocking=2, minor=1)  # counts only, no text
    records.add_findings(review, ["[minor] naming", ("blocking", "no test"), "[minor] long line"])
    records.add_findings(counted, [])
    rows = records.reviews_for(REPO, 7)
    assert [(row["blocking"], row["minor"], len(row["findings"])) for row in rows] == [(2, 2, 4), (2, 1, 0)]
    with pytest.raises(LedgerError):
        records.add_findings(review, ["[minor] kept?", "bad one"])
    assert [(row["blocking"], row["minor"]) for row in records.reviews_for(REPO, 7)] == [(2, 2), (2, 1)]


def test_reviews_and_their_findings_are_read_as_one_snapshot(sandbox, monkeypatch):
    review = records.add_review(REPO, 7, "a1", "devin", findings=["[blocking] loses rows"])
    real, writes = records._dicts, []

    def then_another_process_writes(rows, *more):  # between reading the reviews and reading their findings
        out = real(rows, *more)
        if not writes:
            writes.append("tried")
            other = sqlite3.connect(ledger.path(), timeout=0)
            try:
                other.execute("INSERT INTO findings (review_id, severity, text) VALUES (?, 'minor', 'late')", (review,))
                other.execute("UPDATE reviews SET minor = 1 WHERE id = ?", (review,))
                other.commit()
            except sqlite3.OperationalError:
                writes.append("made to wait")
            finally:
                other.close()
        return out

    monkeypatch.setattr(records, "_dicts", then_another_process_writes)
    row = records.reviews_for(REPO, 7)[0]
    assert writes and (row["blocking"], row["minor"], len(row["findings"])) == (1, 0, 1)


def test_findings_are_all_stored_or_none(sandbox):
    review = records.add_review(REPO, 7, "a1", "devin")
    with pytest.raises(LedgerError):
        records.add_findings(review, ["[minor] kept?", "bad one"])
    with pytest.raises(LedgerError):
        records.add_review(REPO, 7, "a2", "devin", findings=["[minor] ok", ("major", "x")])
    assert raw("SELECT count(*) FROM findings") == [(0,)] and raw("SELECT count(*) FROM reviews") == [(1,)]


def test_the_last_action_for_a_pr_wins(sandbox):
    run = ledger.record_run("triage", REPO, "main", "a1", "2026-01-01T00:00:00+00:00", 5, "ok")
    assert records.last_pr_action(REPO, 7) is None
    records.add_pr_action(REPO, 7, "a1", "triaged", "MERGE", 0.93, "small and tested", run_id=run)
    records.add_pr_action(REPO, 8, "b1", "held", note="waiting for the author")
    last = records.add_pr_action(REPO, 7, "a2", "landed")
    records.add_pr_action("acme/other", 7, "z9", "closed")
    got = records.last_pr_action(REPO, 7)
    assert (got["id"], got["action"], got["sha"], got["verdict"], got["confidence"]) == (last, "landed", "a2", None, None)
    assert [row["action"] for row in records.pr_actions(REPO)] == ["triaged", "held", "landed"]
    triaged = records.pr_actions(REPO, "triaged")
    assert [(r["pr"], r["verdict"], r["confidence"], r["note"], r["run_id"]) for r in triaged] == [
        (7, "MERGE", 0.93, "small and tested", run)]
    with pytest.raises(LedgerError):
        records.pr_actions(REPO, "merged")


def test_an_incident_is_open_until_a_later_action_for_that_pr(sandbox):
    assert records.open_incidents(REPO) == []
    records.add_pr_action(REPO, 7, "a1", "landed")
    first = records.add_pr_action(REPO, 7, "a1", "incident", note="author on base is not the PR author")
    records.add_pr_action(REPO, 8, "b1", "incident", note="other")
    records.add_pr_action(REPO, 8, "b1", "approved", note="checked by hand")
    records.add_pr_action("acme/other", 3, "c1", "incident")
    assert [(row["id"], row["pr"], row["note"]) for row in records.open_incidents(REPO)] == [
        (first, 7, "author on base is not the PR author")]


def test_resolutions_are_listed_for_one_repo_or_all(sandbox):
    records.add_resolution(REPO, 7, "a1", "merge", attempt=1, diagnoser="m-a", solver="m-b", seconds=40, reason="tests fail")
    records.add_resolution(REPO, 7, "a2", "merge", attempt=2, diagnoser="m-a", solver="m-c", seconds=55.5, verified=True)
    records.add_resolution("acme/other", None, "", "instructions", verified=True)
    mine = records.resolutions(REPO)
    assert [(r["attempt"], r["solver"], r["verified"], r["reason"], r["seconds"]) for r in mine] == [
        (1, "m-b", False, "tests fail", 40.0), (2, "m-c", True, "", 55.5)]
    assert [(r["repo"], r["pr"], r["kind"]) for r in records.resolutions()][-1] == ("acme/other", None, "instructions")
    assert [type(r["verified"]) for r in mine] == [bool, bool]


def test_a_baseline_is_kept_once_per_repo_sha_and_command(sandbox):
    assert records.get_baseline(REPO, "a1", "pytest -q") is None
    records.put_baseline(REPO, "a1", "pytest -q", ["tests/test_a.py::test_x", "tests/test_b.py::test_y"], 31.2)
    records.put_baseline(REPO, "a1", "npm test", [], 4)
    got = records.get_baseline(REPO, "a1", "pytest -q")
    assert (got["failures"], got["seconds"]) == (["tests/test_a.py::test_x", "tests/test_b.py::test_y"], 31.2)
    assert records.get_baseline(REPO, "a1", "npm test")["failures"] == []
    assert records.get_baseline(REPO, "a2", "pytest -q") is None and records.get_baseline("acme/other", "a1", "npm test") is None
    records.put_baseline(REPO, "a1", "pytest -q", ["tests/test_a.py::test_x"], 30)
    assert records.get_baseline(REPO, "a1", "pytest -q")["failures"] == ["tests/test_a.py::test_x"]
    assert raw("SELECT count(*) FROM baselines") == [(2,)]
    with pytest.raises(LedgerError):
        records.put_baseline(REPO, "a1", "pytest -q", "tests/test_a.py::test_x", 1)  # one name is not a list


def test_eval_runs_and_results(sandbox):
    run = records.start_eval_run("review", 24, ["devin", "codex"])
    records.add_eval_result(run, "tenant-01", "defect", "devin", category="tenant-scope", model="m-1",
                            verdict="changes_requested", named=True, caught=True, evidence_match=True, score=0.2, seconds=41)
    records.add_eval_result(run, "tenant-01", "defect", "codex", error="timed out")
    records.add_eval_result(run, "move-01", "clean", "devin", category="refactor-move", verdict="approve",
                            false_alarm=False, noise=2, score=0.9, seconds=20.5)
    other = records.start_eval_run("triage", ["a", "b", "c"], ["devin"])
    records.add_eval_result(other, "pr-12", "landed", "devin")
    assert [(r["id"], r["suite"], r["cases"], r["reviewers"], r["finished_at"], r["jev_cost"])
            for r in records.eval_runs()] == [(run, "review", 24, ["devin", "codex"], None, None),
                                              (other, "triage", 3, ["devin"], None, None)]
    records.finish_eval_run(run, 0.37)
    done = records.eval_runs("review")[0]
    assert done["jev_cost"] == 0.37 and done["finished_at"] >= done["started_at"]
    rows = records.eval_results(run)
    assert [(r["case_id"], r["reviewer"]) for r in rows] == [("tenant-01", "devin"), ("tenant-01", "codex"), ("move-01", "devin")]
    assert (rows[0]["named"], rows[0]["caught"], rows[0]["evidence_match"], rows[0]["false_alarm"]) == (True, True, True, None)
    assert (rows[1]["error"], rows[1]["caught"], rows[1]["score"], rows[1]["suite"]) == ("timed out", None, None, "review")
    assert (rows[2]["false_alarm"], rows[2]["noise"], rows[2]["category"], rows[2]["seconds"]) == (False, 2, "refactor-move", 20.5)
    assert rows[0]["named"] is True and rows[0]["caught"] is True and rows[2]["false_alarm"] is False
    assert len(records.eval_results(suite="review")) == 3 and len(records.eval_results()) == 4
    assert [r["label"] for r in records.eval_results(other, "triage")] == ["landed"]
    assert records.eval_results(run, "triage") == [] and records.eval_results(suite="none") == []
    with pytest.raises(LedgerError):  # one answer per case and reviewer in a run, so a resumed run cannot count twice
        records.add_eval_result(run, "tenant-01", "defect", "devin")


def test_an_email_address_never_reaches_the_ledger(sandbox):
    review = records.add_review(REPO, 7, "a1", "devin", error="auth failed for dev@example.com",
                                findings=["[minor] thanks to Sam <sam.lee+x@mail.example.org> for the idea"])
    records.add_pr_action(REPO, 7, "a1", "held", note="asked a.b@example.com to rebase")
    records.add_resolution(REPO, 7, "a1", "gaps", reason="see c@example.com")
    stored = str([raw(f"SELECT * FROM {table}") for table in ("reviews", "findings", "pr_actions", "resolutions")])
    assert "@" not in stored and stored.count("[email removed]") == 4
    with pytest.raises(LedgerError) as caught:  # a name column takes a login or a model name, never an address
        records.add_review(REPO, 7, "a1", "dev@example.com")
    assert "email" in str(caught.value) and review == 1
    pinned = records.add_findings(review, ["[minor] pins lodash@4.17.21 and actions/checkout@v4, ask x@y.example"])
    assert raw("SELECT text FROM findings WHERE id = ?", pinned[0]) == [
        ("pins lodash@4.17.21 and actions/checkout@v4, ask [email removed]",)]


def test_no_column_of_any_table_takes_an_email_address(sandbox):
    run, mail = records.start_eval_run("review", 1, ["devin"]), "dev@example.com"
    for refused in (lambda: records.add_pr_action(f"{mail}/x", 7, "a1", "held"),
                    lambda: records.add_review(REPO, 7, mail, "devin"),
                    lambda: records.add_resolution(f"{mail}/x", 7, "a1", "merge"),
                    lambda: records.add_eval_result(run, "c1", "defect", "devin", category=f"from {mail}"),
                    lambda: records.add_eval_result(run, mail, "defect", "devin"),
                    lambda: records.start_eval_run(f"suite of {mail}", 1, ["devin"]),
                    lambda: records.put_baseline(f"{mail}/x", "a1", "t", [], 1),
                    lambda: records.put_baseline(REPO, mail, "t", [], 1)):
        with pytest.raises(LedgerError) as caught:
            refused()
        assert "email" in str(caught.value)
    name = f"tests/t.py::test_login[{mail}]"  # a test id may carry one: it is stored and compared scrubbed
    records.put_baseline(REPO, "a1", f"pytest -k {mail}", [name, "tests/t.py::test_other"], 1)
    got = records.get_baseline(REPO, "a1", f"pytest -k {mail}")
    assert got["failures"] == ["tests/t.py::test_login[[email removed]]", "tests/t.py::test_other"]
    assert records.scrub(name) == got["failures"][0] and got["command"] == "pytest -k [email removed]"
    stored = str([raw(f"SELECT * FROM {table}") for table in TABLES])
    assert "@" not in stored and raw("SELECT count(*) FROM baselines") == [(1,)]


@pytest.mark.parametrize("reviewers", [[], None, 7, [""], ["devin", 3], "devin,"])
def test_an_eval_run_needs_named_reviewers(sandbox, reviewers):
    with pytest.raises(LedgerError) as caught:
        records.start_eval_run("review", 1, reviewers)
    assert "reviewer" in str(caught.value) and records.eval_runs() == []


def test_a_ledger_that_cannot_be_read_raises_and_is_never_an_empty_answer(tmp_path):
    broken = tmp_path / "ledger.db"
    broken.write_text("this is not a database, " * 200)
    reads = [lambda db: records.reviews_for(REPO, 7, db=db), lambda db: records.open_findings(REPO, 7, db=db),
             lambda db: records.last_pr_action(REPO, 7, db=db), lambda db: records.pr_actions(REPO, db=db),
             lambda db: records.open_incidents(REPO, db=db), lambda db: records.resolutions(db=db),
             lambda db: records.get_baseline(REPO, "a1", "t", db=db), lambda db: records.eval_results(db=db),
             lambda db: records.eval_runs(db=db), lambda db: records.reviews(db=db)]
    for read in reads:
        with pytest.raises(LedgerError):
            read(broken)
    good = tmp_path / "good.db"
    records.put_baseline(REPO, "a1", "t", ["x"], 1, db=good)
    with sqlite3.connect(good) as conn:
        conn.execute("UPDATE baselines SET failures_json = '{not json'")
    with pytest.raises(LedgerError) as caught:
        records.get_baseline(REPO, "a1", "t", db=good)
    assert "damaged" in str(caught.value)
    with sqlite3.connect(good) as conn:
        conn.execute("UPDATE baselines SET failures_json = '{}'")  # JSON, but not a list of names
    with pytest.raises(LedgerError) as caught:
        records.get_baseline(REPO, "a1", "t", db=good)
    assert "damaged" in str(caught.value)
    with sqlite3.connect(good) as conn:
        conn.execute("DROP TABLE pr_actions")
        conn.execute("DROP TABLE findings")
    for read in (lambda: records.pr_actions(REPO, db=good), lambda: records.open_incidents(REPO, db=good),
                 lambda: records.last_pr_action(REPO, 7, db=good), lambda: records.reviews(db=good),
                 lambda: records.reviews_for(REPO, 7, db=good), lambda: records.open_findings(REPO, 7, db=good)):
        with pytest.raises(LedgerError):
            read()


def test_deleting_a_review_or_an_eval_run_takes_its_rows_and_foreign_keys_hold(sandbox):
    review = records.add_review(REPO, 7, "a1", "devin", findings=["[minor] one"])
    run = records.start_eval_run("review", 1, ["devin"])
    records.add_eval_result(run, "c1", "clean", "devin")
    with sqlite3.connect(ledger.path()) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO findings (review_id, severity, text) VALUES (99, 'minor', 'x')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO findings (review_id, severity, text) VALUES (?, 'major', 'x')", (review,))
        conn.execute("DELETE FROM reviews")
        conn.execute("DELETE FROM eval_runs")
    assert raw("SELECT count(*) FROM findings") == [(0,)] and raw("SELECT count(*) FROM eval_results") == [(0,)]
