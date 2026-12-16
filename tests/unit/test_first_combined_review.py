"""The first combined review of this repo (evals/first-combined-review): the numbers quoted from it are
recomputed here, so docs/process-review.md and the data's own README cannot drift from the data."""
import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "evals" / "first-combined-review"

with open(HERE / "blocking.csv", newline="", encoding="utf-8") as handle:
    ROWS = list(csv.DictReader(handle))
CONFIRMED = [row for row in ROWS if row["proof"] == "confirmed"]
DISPUTED = [row for row in ROWS if row["proof"] == "disputed"]


def test_every_blocking_finding_is_one_row_and_was_either_confirmed_or_disputed():
    assert [int(row["finding"]) for row in ROWS] == list(range(1, 94))
    assert (len(CONFIRMED), len(DISPUTED)) == (12, 81)


def test_every_confirmed_finding_was_real_or_partly_real_and_names_the_pull_request_that_fixed_it():
    assert Counter(row["after_reading_the_code"] for row in CONFIRMED) == {"real": 8, "partly real": 4}
    assert {row["fixed_in"] for row in CONFIRMED} == {"#84", "#85", "#86", "#88"}


def test_of_the_disputed_ones_none_was_real_and_one_was_a_line_of_the_contract():
    assert Counter(row["after_reading_the_code"] for row in DISPUTED) == {"not real": 80, "contract text": 1}
    assert all(not row["fixed_in"] for row in DISPUTED if row["after_reading_the_code"] == "not real")


def test_thirteen_of_the_93_pointed_at_something_to_change():
    assert sum(row["after_reading_the_code"] != "not real" for row in ROWS) == 13


def test_the_documents_quote_these_numbers():
    review = " ".join((ROOT / "docs" / "process-review.md").read_text(encoding="utf-8").split())
    readme = " ".join((HERE / "README.md").read_text(encoding="utf-8").split())
    run = json.loads((HERE / "run.json").read_text(encoding="utf-8"))
    assert (run["blocking"], run["outcome"]) == (len(ROWS), "fail")
    hours, minutes = divmod(run["seconds"] // 60, 60)
    for text in (f"{run['blocking']} blocking and {run['minor']} minor findings", f"{run['diff_bytes']:,} bytes",
                 f"{run['files']} files", f"{run['pieces']} pieces", f"{hours} hours {minutes} minutes"):
        assert text in review and text in readme, text
    assert f"at least {run['pieces'] - len(CONFIRMED)} of the {run['pieces']}" in review
    for text in ("All 12 findings confirmed by a failing test were real or partly real",
                 "13 of the 93 blocking findings pointed at something to change"):
        assert text in review and text in readme, text
    assert "8 as described and 4 in a narrower case" in review
    assert "none real and one that was a contract line" in readme and "80 not real" in review
