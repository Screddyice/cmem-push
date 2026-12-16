import json

import pytest

from cmem_push import CmemError, evalcases
from test_eval_support import cases_in, make_case


def test_the_shipped_review_cases_all_load():
    cases = evalcases.load(evalcases.SHIPPED / "review" / "cases")
    assert len(cases) == 24 and [c.id for c in cases] == sorted(c.id for c in cases)
    assert sum(c.label == "defect" for c in cases) == 16
    one = next(c for c in cases if c.id == "tenant-scope-invoice-hard-delete")
    assert (one.label, one.category, one.severity) == ("defect", "tenant-scope", "blocking")
    assert "org_id" in one.evidence and one.defect.startswith("delete_draft_invoice")
    assert one.diff.startswith("diff --git") and one.title == "Let admins permanently delete draft invoices"
    clean = next(c for c in cases if c.label == "clean")
    assert clean.defect == "" and clean.evidence == () and clean.trap


def test_a_repo_with_its_own_cases_uses_them_and_any_other_repo_gets_the_shipped_set(tmp_path):
    assert evalcases.folder(tmp_path) == evalcases.SHIPPED / "review" / "cases"
    assert evalcases.folder(None) == evalcases.SHIPPED / "review" / "cases"
    make_case(cases_in(tmp_path), "own-case")
    assert evalcases.folder(tmp_path) == cases_in(tmp_path)
    assert [c.id for c in evalcases.load(evalcases.folder(tmp_path))] == ["own-case"]


def test_no_cases_folder_is_blocked_and_an_empty_one_too(tmp_path):
    with pytest.raises(CmemError, match="no cases folder") as stop:
        evalcases.load(tmp_path / "missing")
    assert stop.value.exit_code == 3
    with pytest.raises(CmemError, match="holds no cases") as stop:
        evalcases.load(tmp_path)
    assert stop.value.exit_code == 3


@pytest.mark.parametrize("change, why", [
    ({"label": "maybe"}, "label"),
    ({"severity": "huge"}, "severity"),
    ({"id": "another-name"}, "id"),
    ({"title": "  "}, "title"),
    ({"defect": ""}, "defect"),
    ({"evidence": []}, "evidence"),
    ({"evidence": ["Org Filter"]}, "lowercase"),
    ({"evidence": "tenant"}, "evidence"),
    ({"category": ""}, "category"),
])
def test_a_bad_case_is_a_config_error_that_names_the_case(tmp_path, change, why):
    make_case(tmp_path, "good-case")
    make_case(tmp_path, "bad-case", **change)
    with pytest.raises(CmemError, match=why) as stop:
        evalcases.load(tmp_path)
    assert stop.value.exit_code == 2 and "bad-case" in str(stop.value)


def test_a_clean_case_with_an_answer_key_and_a_case_with_no_diff_are_refused(tmp_path):
    make_case(tmp_path, "clean-one", label="clean", defect="something is wrong")
    with pytest.raises(CmemError, match="clean-one.*defect"):
        evalcases.load(tmp_path)
    case = make_case(tmp_path / "b", "no-diff")
    (case / "change.diff").unlink()
    with pytest.raises(CmemError, match="no-diff.*change.diff") as stop:
        evalcases.load(tmp_path / "b")
    assert stop.value.exit_code == 2
    case = make_case(tmp_path / "c", "not-a-diff", diff="just words\n")
    with pytest.raises(CmemError, match="not-a-diff.*git-format"):
        evalcases.load(tmp_path / "c")
    case = make_case(tmp_path / "d", "broken-meta")
    (case / "meta.json").write_text("{nope")
    with pytest.raises(CmemError, match="broken-meta.*meta.json"):
        evalcases.load(tmp_path / "d")
    (case / "meta.json").write_text(json.dumps(["a list"]))
    with pytest.raises(CmemError, match="broken-meta.*object"):
        evalcases.load(tmp_path / "d")


def test_a_case_that_looks_like_it_holds_a_secret_is_never_loaded(tmp_path):
    key = "AKIA" + "ABCDEFGHIJKLMNOP"
    make_case(tmp_path, "leaky", description=f"uses {key}")
    with pytest.raises(CmemError, match="leaky.*secret") as stop:
        evalcases.load(tmp_path)
    assert stop.value.exit_code == 2 and key not in str(stop.value)


def test_files_beside_the_cases_are_ignored(tmp_path):
    make_case(tmp_path, "only-case")
    (tmp_path / "README.md").write_text("notes\n")
    (tmp_path / ".hidden").mkdir()
    assert [c.id for c in evalcases.load(tmp_path)] == ["only-case"]


def test_select_by_glob_and_limit(tmp_path):
    for name in ("clean-a", "clean-b", "clean-c"):
        make_case(tmp_path, name, label="clean")
    for name in ("tenant-a", "tenant-b", "logic-a"):
        make_case(tmp_path, name)
    cases = evalcases.load(tmp_path)
    assert [c.id for c in evalcases.select(cases)] == [c.id for c in cases]
    assert [c.id for c in evalcases.select(cases, "tenant-*")] == ["tenant-a", "tenant-b"]
    assert [c.id for c in evalcases.select(cases, "*-a", 2)] == ["logic-a", "clean-a"]
    # a small run still holds both kinds: defect and clean take turns, each in id order
    assert [c.id for c in evalcases.select(cases, limit=4)] == ["logic-a", "clean-a", "tenant-a", "clean-b"]
    assert len(evalcases.select(cases, limit=99)) == 6
    with pytest.raises(CmemError, match="matches no case") as stop:
        evalcases.select(cases, "nothing-*")
    assert stop.value.exit_code == 2
    with pytest.raises(CmemError, match="limit") as stop:
        evalcases.select(cases, limit=0)
    assert stop.value.exit_code == 2
