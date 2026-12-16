"""The real-history benchmark in evals/real-history: the numbers quoted from it are recomputed here, so
the review of the pipeline (docs/process-review.md) and the benchmark's own README cannot drift from it."""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "evals" / "real-history"


def rows(name):
    with open(HERE / name, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


CASES = {row["case"]: row for row in rows("cases.csv")}
ANSWERS = [dict(row, **{key: CASES[row["case"]][key] for key in ("label", "severity")}) for row in rows("answers.csv")]
ANSWERED = [row for row in ANSWERS if row["answered"] == "yes"]


def of(reviewer, kind):
    wanted = {"blocking": ("defect", "blocking"), "clean": ("clean", "")}[kind]
    return [row for row in ANSWERED if row["reviewer"] == reviewer and (row["label"], row["severity"]) == wanted]


def count(found, column):
    return f"{sum(row[column] == 'yes' for row in found)} of {len(found)}"


def test_the_set_is_42_cases_each_put_to_two_reviewers():
    kinds = [(row["label"], row["severity"]) for row in CASES.values()]
    assert (kinds.count(("defect", "blocking")), kinds.count(("defect", "minor")), kinds.count(("clean", ""))) == (10, 10, 22)
    assert len(ANSWERS) == 84 and {(row["case"], row["reviewer"]) for row in ANSWERS} == {
        (case, reviewer) for case in CASES for reviewer in ("cursor", "devin")}
    assert [sum(row["reviewer"] == who for row in ANSWERED) for who in ("cursor", "devin")] == [41, 39]
    assert all(row["fix_sha"] for row in CASES.values() if row["label"] == "defect"), "a defect names the commit that fixed it"


def test_how_often_a_review_names_a_real_blocking_defect():
    assert count(of("cursor", "blocking"), "caught") == "5 of 10" and count(of("devin", "blocking"), "caught") == "4 of 10"
    assert count(of("cursor", "blocking"), "named") == "9 of 10" and count(of("devin", "blocking"), "named") == "7 of 10"
    caught = {}
    for row in of("cursor", "blocking") + of("devin", "blocking"):
        caught.setdefault(row["case"], []).append(row["caught"] == "yes")
    assert all(len(both) == 2 for both in caught.values()), "both reviewers answered every blocking case"
    assert (sum(any(both) for both in caught.values()), sum(all(both) for both in caught.values())) == (6, 3)
    quiet = [row for row in of("devin", "blocking") if row["blocking_findings"] == "0"]
    assert len(quiet) == 3 and not [row for row in of("cursor", "blocking") if row["blocking_findings"] == "0"]


def test_how_often_a_clean_change_gets_a_blocking_finding():
    assert count(of("cursor", "clean"), "false_alarm") == "15 of 21" and count(of("devin", "clean"), "false_alarm") == "8 of 19"


def test_how_long_an_answer_takes():
    for who, over_70, over_150 in (("cursor", 11, 1), ("devin", 10, 4)):
        seconds = [float(row["seconds"]) for row in ANSWERED if row["reviewer"] == who]
        assert (sum(s > 70 for s in seconds), sum(s > 150 for s in seconds)) == (over_70, over_150)


def test_what_a_score_of_five_hundredths_or_more_means():
    high = [row for row in ANSWERED if float(row["score"]) >= 0.05]
    safe = [row for row in high if row["label"] == "clean" or row["severity"] == "minor"]
    assert (len(ANSWERED), len(high), len(safe)) == (80, 40, 36)


def test_the_documents_quote_these_numbers():
    review = " ".join((ROOT / "docs" / "process-review.md").read_text(encoding="utf-8").split())
    readme = " ".join((HERE / "README.md").read_text(encoding="utf-8").split())
    for said in ("80 were answered: Cursor 41, Devin 39", "Cursor 5 of 10, Devin 4 of 10, either 6 of 10", "Cursor 15 of 21, Devin 8 of 19",
                 "Cursor 9 of 10, Devin 7 of 10", "11 of 41 Cursor answers", "Of 40 real-history answers that scored 0.05 or more, 36"):
        assert said in review, said
    for said in ("80 were answered (Cursor 41, Devin 39)", "| 5 of 10 | 4 of 10 |", "| 9 of 10 | 7 of 10 |", "| 15 of 21 | 8 of 19 |", "| 11 of 41 | 10 of 39 |",
                 "| 1 of 41 | 4 of 39 |", "caught 6 of the 10 blocking defects, and both caught 3", "40 scored 0.05 or more, and 36"):
        assert said in readme, said


def test_the_columns_mean_what_the_readme_says():
    """caught and false_alarm follow the product's own eval scoring (evalscore.judge)."""
    for row in ANSWERED:
        blocking = int(row["blocking_findings"])
        if row["label"] == "clean":
            assert (row["named"], row["caught"]) == ("", "") and row["false_alarm"] == ("yes" if blocking else "no"), row
        elif row["severity"] == "minor":
            assert row["caught"] == row["named"] and row["false_alarm"] == "", row
        else:
            assert row["caught"] == "no" or (row["named"] == "yes" and blocking), row
            assert row["false_alarm"] == ("yes" if blocking and row["caught"] == "no" else "no"), row
    assert all(not row["seconds"] and not row["score"] for row in ANSWERS if row["answered"] == "no")
