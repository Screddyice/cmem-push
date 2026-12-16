"""Taking stock: the state of an open PR from the last thing recorded about it."""
import pytest

from cmem_push import CmemError, records, triage_stock as stock

SHA, NEW = "a" * 40, "b" * 40
AUTHOR = "octo"


def row(action, sha=SHA, at="2026-12-01T10:00:00+00:00", note="", verdict=None):
    return {"action": action, "sha": sha, "at": at, "note": note, "verdict": verdict, "source": "ledger"}


def take(last, head=SHA, pushed_at="2026-11-30T00:00:00Z", comments=()):
    return stock.take(last, head, pushed_at, list(comments), AUTHOR)


def comment(author, at):
    return {"author": author, "created_at": at}


def test_a_pr_with_no_row_is_new_and_gets_a_verdict():
    found = take(None)
    assert (found.state, found.judge, found.approved) == ("new", True, False)


def test_a_blocked_pr_is_looked_at_again_only_when_the_head_moved_or_the_author_replied():
    quiet = take(row("blocked", note="needs a test"), comments=[comment("someone-else", "2026-12-05T00:00:00Z"),
                                                                 comment(AUTHOR, "2026-11-20T00:00:00Z")])
    assert (quiet.state, quiet.judge) == ("blocked", False) and "nothing new from the author" in quiet.why
    assert "needs a test" in quiet.why
    pushed = take(row("blocked"), head=NEW)
    assert pushed.judge and pushed.why.endswith("; the head moved since")
    replied = take(row("blocked"), comments=[comment("Octo", "2026-12-02T00:00:00Z")])
    assert replied.judge and replied.why.endswith("; the author replied since")
    both = take(row("blocked"), head=NEW, comments=[comment(AUTHOR, "2026-12-02T00:00:00Z")])
    assert both.judge and both.why.endswith("; the head moved and the author replied since")


def test_a_moved_head_is_never_put_down_to_the_author():
    """Anyone who may edit the branch can move it, and take() is not told who did."""
    others = [comment("a-maintainer", "2026-12-03T00:00:00Z")]
    for last, pushed_at in ((row("blocked"), "2026-11-30T00:00:00Z"), (row("blocked", sha=""), "2026-12-02T00:00:00Z")):
        found = take(last, head=NEW, pushed_at=pushed_at, comments=others)
        assert found.judge and "the head moved" in found.why and "author" not in found.why


def test_a_row_without_a_sha_tells_a_push_by_the_head_commit_date():
    imported = row("blocked", sha="")
    assert not take(imported, pushed_at="2026-11-30T00:00:00Z").judge
    assert take(imported, pushed_at="2026-12-02T00:00:00Z").judge
    assert not take(imported, pushed_at=None).judge  # unknown is not a push


def test_a_held_pr_is_left_alone_and_its_new_activity_is_reported():
    quiet = take(row("held"))
    assert (quiet.state, quiet.judge) == ("held", False) and "no new activity" in quiet.why
    busy = take(row("held"), head=NEW, comments=[comment("x", "2026-12-03T00:00:00Z"),
                                                  comment("y", "2026-12-04T00:00:00Z")])
    assert not busy.judge and "new commits" in busy.why and "2 new comments" in busy.why


def test_an_approved_pr_is_triaged_afresh_with_protected_paths_allowed():
    found = take(row("approved"))
    assert (found.state, found.judge, found.approved) == ("approved", True, True)


@pytest.mark.parametrize("action", ["landed", "closed"])
def test_a_pr_the_ledger_calls_done_but_is_open_says_why(action):
    same = take(row(action))
    assert (same.state, same.judge) == ("done", False)
    assert action in same.why and "2026-12-01" in same.why and "still open" in same.why and SHA[:7] in same.why
    moved = take(row(action), head=NEW)
    assert moved.state == "done" and moved.judge and "new commits" in moved.why


def test_a_triaged_pr_keeps_its_verdict_until_the_head_moves():
    carried = take(row("triaged", verdict="REWORK"))
    assert (carried.state, carried.judge) == ("triaged", False) and "REWORK" in carried.why
    assert take(row("triaged", verdict="REWORK"), head=NEW).state == "new"


def test_an_open_incident_is_left_for_stage_and_other_rows_start_over():
    incident = take(row("incident", note="author mismatch"))
    assert (incident.state, incident.judge) == ("incident", False) and "author mismatch" in incident.why
    assert take(row("finished")).state == "new" and take(row("skipped")).judge


# --- the rows: this ledger and an imported one -------------------------------------------------

HEADER = "ts\tpr\tphase\taction\tmerge_sha\tpr_author\tcoauthors\tnote\n"


def ledger_file(tmp_path, *lines, header=HEADER):
    path = tmp_path / ".scratch" / "community" / "ledger.tsv"
    path.parent.mkdir(parents=True)
    path.write_text(header + "".join(line + "\n" for line in lines))
    return ".scratch/community/ledger.tsv"


def test_an_imported_ledger_keeps_only_number_action_sha_and_note(tmp_path):
    name = ledger_file(
        tmp_path,
        "2026-11-01T10:00:00Z\t12\trun1\tblocked\t-\tocto\t-\tneeds tests",
        "2026-11-02T10:00:00Z\t12\trun2\tmerged\t" + SHA + "\tocto\tpat <pat@example.com>\tlanded, thanks pat@example.com",
        "2026-11-03T10:00:00Z\t13\trun2\tsiloed\t-\tocto\t-\tonboarding",
        "2026-11-03T10:00:00Z\t14\trun2\tissue-closed\t-\tocto\t-\tan issue, not a PR",
        "2026-11-03T10:00:00Z\t15\trun2\tdanced\t-\tocto\t-\twhat",
        "not a row")
    rows, notes = stock.imported(tmp_path, name)
    assert rows[12] == {"action": "landed", "sha": SHA, "at": "2026-11-02T10:00:00Z", "verdict": None,
                        "note": "landed, thanks [email removed]", "source": name}
    assert rows[13]["action"] == "held" and rows[13]["sha"] == ""
    assert set(rows) == {12, 13}, "issue rows and unknown actions are no PR history"
    assert any("danced" in note for note in notes) and any("1 line" in note for note in notes)
    assert "octo" not in str(rows) and "pat" not in str(rows[12]).replace("[email removed]", "")


def test_a_ledger_without_a_header_is_read_in_the_sweep_column_order(tmp_path):
    name = ledger_file(tmp_path, "2026-11-01T10:00:00Z\t7\trun1\texperimental\t-\tocto\t-\towner's own", header="")
    rows, _ = stock.imported(tmp_path, name)
    assert rows[7]["action"] == "held" and rows[7]["note"] == "owner's own"


def test_a_missing_import_is_reported_and_a_broken_one_is_a_config_error(tmp_path):
    assert stock.imported(tmp_path, "") == ({}, [])
    rows, notes = stock.imported(tmp_path, "no/such.tsv")
    assert rows == {} and "no/such.tsv" in notes[0] and "not found" in notes[0]
    (tmp_path / "bad.tsv").write_text("when\twhat\n1\t2\n")
    with pytest.raises(CmemError) as caught:
        stock.imported(tmp_path, "bad.tsv")
    assert caught.value.exit_code == 2 and "pr" in str(caught.value)
    with pytest.raises(CmemError, match="outside"):
        stock.imported(tmp_path, "../elsewhere.tsv")


def test_the_newest_row_wins_between_this_ledger_and_the_import(tmp_path, sandbox):
    name = ledger_file(tmp_path,
                       "2020-01-01T00:00:00Z\t1\trun\tblocked\t-\to\t-\told import",
                       "2099-01-01T00:00:00Z\t2\trun\tapproved\t-\to\t-\tnewer import",
                       "2020-01-01T00:00:00Z\t3\trun\theld\t-\to\t-\tonly import")
    records.add_pr_action("acme/widget", 1, SHA, "triaged", verdict="MERGE", confidence=0.9, note="ours")
    records.add_pr_action("acme/widget", 2, SHA, "blocked", note="ours")
    records.add_pr_action("other/repo", 3, SHA, "closed")
    imported, _ = stock.imported(tmp_path, name)
    last = stock.last_rows("acme/widget", imported)
    assert (last[1]["action"], last[1]["verdict"], last[1]["source"]) == ("triaged", "MERGE", "ledger")
    assert (last[2]["action"], last[2]["note"]) == ("approved", "newer import")
    assert last[3]["action"] == "held" and 4 not in last


@pytest.mark.parametrize("later", ["finished", "skipped"])
def test_a_finished_or_skipped_row_keeps_the_state_the_row_before_it_gave(sandbox, later):
    for number, action in enumerate(("approved", "held", "blocked"), 1):
        records.add_pr_action("acme/widget", number, SHA, action, note="why")
        records.add_pr_action("acme/widget", number, NEW, later)
    records.add_pr_action("acme/widget", 4, NEW, later)
    last = stock.last_rows("acme/widget")
    assert take(last[1], head=NEW).approved
    assert take(last[2], head=NEW).state == "held"
    assert take(last[3], head=NEW).judge and take(last[3], head=NEW).state == "blocked"
    assert take(last[4], head=NEW).state == "new", "there is no row before it"


def test_an_imported_skipped_row_keeps_the_state_before_it_too(tmp_path, sandbox):
    name = ledger_file(tmp_path,
                       "2026-11-01T10:00:00Z\t1\trun1\theld\t-\to\t-\twaits",
                       "2026-11-02T10:00:00Z\t1\trun2\tskipped\t-\to\t-\t",
                       "2099-01-01T00:00:00Z\t2\trun2\tskipped\t-\to\t-\t")
    records.add_pr_action("acme/widget", 2, SHA, "approved")
    last = stock.last_rows("acme/widget", stock.imported(tmp_path, name)[0])
    assert (last[1]["action"], last[1]["note"]) == ("held", "waits")
    assert last[2]["action"] == "approved"
