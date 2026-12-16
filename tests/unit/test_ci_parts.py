"""CI runs the suite in parts side by side. Every test file must run in exactly one part."""
import subprocess
import sys
from pathlib import Path

import pytest

import ci_parts

ROOT = Path(__file__).resolve().parents[2]


def every_test_file():
    return sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").rglob("test_*.py"))


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 6, 8])
def test_every_test_file_is_in_exactly_one_part(n):
    parts = [ci_parts.part(k, n) for k in range(1, n + 1)]
    flat = [name for names in parts for name in names]
    assert sorted(flat) == every_test_file() and len(flat) == len(set(flat))
    assert all(parts), "no part is empty"


def tree(tmp_path, names):
    tests = tmp_path / "tests"
    for name, size in names.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x" * size)
    (tests / "conftest.py").write_text("")
    (tests / "fakes").mkdir(exist_ok=True)
    (tests / "fakes" / "helper.py").write_text("")
    return tests


def test_a_file_added_later_is_picked_up_with_no_edit(tmp_path):
    tests = tree(tmp_path, {f"tests/unit/test_{i:02}.py": 100 for i in range(12)})
    before = {name for k in (1, 2, 3) for name in ci_parts.part(k, 3, tests)}
    assert before == {f"tests/unit/test_{i:02}.py" for i in range(12)}, "only test_*.py files are parts"
    tree(tmp_path, {"tests/e2e/test_new.py": 100})
    after = [name for k in (1, 2, 3) for name in ci_parts.part(k, 3, tests)]
    assert sorted(after) == sorted(before | {"tests/e2e/test_new.py"})


def test_the_split_is_deterministic():
    assert [ci_parts.part(k, 4) for k in range(1, 5)] == [ci_parts.part(k, 4) for k in range(1, 5)]


def test_adding_one_file_moves_only_the_files_at_the_cuts():
    weights = [(f"tests/unit/test_{i:03}.py", 100 + (i * 37) % 90) for i in range(200)]
    before = {name: k for k, names in enumerate(ci_parts.split(weights, 4)) for name in names}
    grown = sorted(weights + [("tests/unit/test_050a.py", 150)])
    after = {name: k for k, names in enumerate(ci_parts.split(grown, 4)) for name in names}
    moved = [name for name in before if before[name] != after[name]]
    assert len(moved) <= 3, moved


def test_the_parts_are_balanced_by_weight_not_by_file_count():
    weights = [("tests/e2e/test_slow.py", 900)] + [(f"tests/unit/test_{i}.py", 100) for i in range(9)]
    parts = ci_parts.split(sorted(weights), 2)
    assert parts[0] == ["tests/e2e/test_slow.py"] and len(parts[1]) == 9


@pytest.mark.parametrize("argv", [[], ["1"], ["1", "2", "3"], ["x", "4"], ["1", "four"], ["0", "4"], ["5", "4"],
                                  ["-1", "4"], ["1", "0"]])
def test_a_bad_k_or_n_is_a_usage_error(argv, capsys):
    assert ci_parts.main(argv) == 2
    out, err = capsys.readouterr()
    assert out == "" and "usage" in err


def test_more_parts_than_files_is_a_usage_error_not_an_empty_run(tmp_path, capsys):
    tests = tree(tmp_path, {"tests/unit/test_a.py": 10})
    assert ci_parts.main(["1", "1"], tests) == 0
    assert sorted(ci_parts.main([k, "2"], tests) for k in ("1", "2")) == [0, 2], "one of two parts is empty"
    assert "no test files" in capsys.readouterr().err


def test_the_script_prints_one_path_a_line_from_the_repo_root():
    result = subprocess.run([sys.executable, "tests/ci_parts.py", "2", "4"], cwd=ROOT, capture_output=True,
                            text=True, check=True)
    names = result.stdout.split()
    assert names == ci_parts.part(2, 4) and all((ROOT / name).is_file() for name in names)
