import json

import pytest
from fakes.model_fakes import SERVED, fake_router  # noqa: F401

from cmem_push import config, gates, splitting

BODY = "x = 1\n" * 40  # about 240 bytes of file, 400 of diff


@pytest.fixture
def change(git_repo):
    """change(files, settings, seed, removed, renamed) -> (cfg, the change from the base to the branch)."""
    def make(files, settings=None, seed=None, removed=(), renamed=()):
        (git_repo.path / config.FILE).write_text(json.dumps(settings or {}))
        base = git_repo.git("rev-parse", "HEAD")
        for name, content in (seed or {}).items():
            base = git_repo.commit(name, content, "base")
        git_repo.git("checkout", "-q", "-b", "feat")
        for name in removed:
            git_repo.git("rm", "-q", "--", name)
        for old, new in renamed:
            (git_repo.path / new).parent.mkdir(parents=True, exist_ok=True)
            git_repo.git("mv", old, new)
        for name, content in files.items():
            head = git_repo.commit(name, content, "change")
        cfg = config.load(git_repo.path)
        return cfg, gates.read(cfg, git_repo.path, base, head)
    return make


def plan(git_repo, made, **more):
    return splitting.plan(made[0], git_repo.path, made[1], **{"propose": None, **more})


def files(found):
    return [part["files"] for part in found.parts]


SMALL = {"limits": {"diff_bytes": 700}}  # room for one source file with its test, not for two


def test_a_source_file_travels_with_its_test_and_parts_fill_up_to_the_limit(git_repo, change):
    made = change({"src/alpha.py": BODY, "tests/test_alpha.py": "def test_a():\n    assert True\n",
                   "src/beta.py": BODY, "tests/test_beta.py": "def test_b():\n    assert True\n"}, SMALL)
    found = plan(git_repo, made)
    assert files(found) == [["src/alpha.py", "tests/test_alpha.py"], ["src/beta.py", "tests/test_beta.py"]]
    assert all(part["bytes"] <= 700 and not part["over"] for part in found.parts) and found.sure and found.asked == ""


def test_what_is_imported_comes_first(git_repo, change):
    made = change({"src/alpha.py": "from src import zeta\n" + BODY, "tests/test_alpha.py": "import src.alpha\n",
                   "src/zeta.py": BODY, "tests/test_zeta.py": "import src.zeta\n"}, SMALL)
    assert files(plan(git_repo, made)) == [["src/zeta.py", "tests/test_zeta.py"], ["src/alpha.py", "tests/test_alpha.py"]]


def test_files_that_import_each_other_become_one_unit(git_repo, change):
    made = change({"src/alpha.py": "from src import beta\n" + BODY, "src/beta.py": "from src import alpha\n" + BODY,
                   "src/gamma.py": BODY}, SMALL)
    found = plan(git_repo, made, needs_tests=False)
    assert files(found) == [["src/alpha.py", "src/beta.py"], ["src/gamma.py"]]
    assert found.parts[0]["over"] and found.sure, "one unit over the limit is its own part, and the order is known"
    assert any("import each other" in note for note in found.notes)


def test_a_renamed_file_keeps_its_old_and_new_name_in_one_part(git_repo, change):
    made = change({"src/beta.py": BODY}, SMALL, seed={"lib/old.py": BODY * 3}, renamed=[("lib/old.py", "src/new.py")])
    found = plan(git_repo, made, needs_tests=False)
    assert ["lib/old.py", "src/new.py"] in [unit for part in found.parts for unit in part["units"]]


def test_split_pairs_and_deleted_files_are_handled(git_repo, change):
    pairs = {**SMALL, "split": {"pairs": [{"source": "db/*.sql", "tests": "src/models.py"}]}}
    made = change({"db/0002.sql": "create table t (id int);\n", "src/models.py": BODY, "src/other.py": BODY}, pairs,
                  seed={"src/gone.py": "y = 2\n" * 40}, removed=["src/gone.py"])
    found = files(plan(git_repo, made, needs_tests=False))
    assert found == [["db/0002.sql", "src/models.py"], ["src/gone.py"], ["src/other.py"]]


def test_a_lockfile_rides_along_without_counting(git_repo, change):
    made = change({"src/alpha.py": BODY, "tests/test_alpha.py": "import src.alpha\n", "uv.lock": "x\n" * 5000}, SMALL)
    found = plan(git_repo, made, needs_tests=False)
    assert sum(part["bytes"] for part in found.parts) == made[1].size.bytes < 700
    assert "uv.lock" in [name for part in found.parts for name in part["files"]]


GO = {"pkg/store/store.go": "package store\n" + "// x\n" * 60, "pkg/api/api.go": "package api\n" + "// x\n" * 60}


def test_an_order_that_cannot_be_read_from_the_files_is_proposed_by_the_router(git_repo, change, fake_router):
    fake_router.set(entry={**SERVED, "reply": "2 1"})
    made = change(GO, {"limits": {"diff_bytes": 500}})
    found = splitting.plan(made[0], git_repo.path, made[1], needs_tests=False)
    assert files(found) == [["pkg/store/store.go"], ["pkg/api/api.go"]] and found.asked == "claude-opus-5-5"
    assert not found.sure and any(".go" in note for note in found.notes)
    call = fake_router.calls()[0]
    assert "--read-only" in call["argv"] and call["argv"][call["argv"].index("--host") + 1] == "claude"
    assert "1: pkg/api/api.go" in call["stdin"] and "2: pkg/store/store.go" in call["stdin"]


@pytest.mark.parametrize("state", [{"entry": {**SERVED, "reply": "The store comes first, I think."}},
                                   {"entry": {**SERVED, "reply": "1 1"}}, {"entry": {**SERVED, "reply": "2 1 3"}},
                                   {"entry": {**SERVED, "ok": False, "exit": 1}, "code": 1}, {"stdout": "not json"}])
def test_a_proposal_that_is_not_an_order_changes_nothing_and_stops_nothing(git_repo, change, fake_router, state):
    fake_router.set(**state)
    made = change(GO, {"limits": {"diff_bytes": 500}})
    found = splitting.plan(made[0], git_repo.path, made[1], needs_tests=False)
    assert files(found) == [["pkg/api/api.go"], ["pkg/store/store.go"]] and found.asked == ""
    assert any("the order was kept" in note for note in found.notes)


def test_no_router_at_all_stops_nothing(git_repo, change, monkeypatch, sandbox):
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(sandbox / "no-router-here"))
    made = change(GO, {"limits": {"diff_bytes": 500}})
    found = splitting.plan(made[0], git_repo.path, made[1], needs_tests=False)
    assert len(found.parts) == 2 and any("the order was kept" in note for note in found.notes)


def test_a_proposal_cannot_put_a_file_before_what_it_imports(git_repo, change):
    made = change({**GO, "src/alpha.py": "from src import zeta\n" + BODY, "src/zeta.py": BODY},
                  {"limits": {"diff_bytes": 500}})
    found = plan(git_repo, made, needs_tests=False, propose=lambda units, notes: [3, 2, 1, 0])
    order = [name for part in found.parts for name in part["files"]]
    assert order.index("src/zeta.py") < order.index("src/alpha.py"), "imports that were read still hold"
    assert order.index("pkg/store/store.go") < order.index("pkg/api/api.go"), "the proposal decides the rest"


def test_a_part_with_production_code_and_no_test_joins_its_neighbour(git_repo, change):
    made = change({"src/alpha.py": BODY, "src/beta.py": BODY, "tests/test_beta.py": "import src.beta\n",
                   "src/gamma.py": BODY}, {"limits": {"diff_bytes": 500}})
    assert files(plan(git_repo, made, needs_tests=False)) == [["src/alpha.py"], ["src/beta.py", "tests/test_beta.py"],
                                                             ["src/gamma.py"]]
    found = plan(git_repo, made)
    assert files(found) == [["src/alpha.py", "src/beta.py", "tests/test_beta.py", "src/gamma.py"]]
    assert found.parts[0]["over"] and found.parts[0]["bytes"] == made[1].size.bytes
    assert sum("no test" in note for note in found.notes) == 2


DOCS = {"README.md": "# widget\n\n## Alpha\n\nalpha sorts.\n\n## Beta\n\nbeta prints.\n", "src/alpha.py": BODY,
        "tests/test_alpha.py": "import src.alpha\n", "src/beta.py": BODY, "tests/test_beta.py": "import src.beta\n"}


def test_every_part_gets_its_own_part_of_the_readme_change(git_repo, change):
    made = change(DOCS, {"limits": {"diff_bytes": 1100}})
    found = plan(git_repo, made)
    assert files(found) == [["README.md", "src/alpha.py", "tests/test_alpha.py"],
                            ["README.md", "src/beta.py", "tests/test_beta.py"]] and found.notes == []
    assert "alpha sorts" in found.parts[0]["readme"] and "beta" not in found.parts[0]["readme"]
    assert found.parts[1]["readme"] == DOCS["README.md"] and not any(part["over"] for part in found.parts)


def test_the_readme_travels_whole_when_the_rule_is_off(git_repo, change):
    limits = {"limits": {"diff_bytes": 1100}}
    found = plan(git_repo, change(DOCS, {**limits, "gates": {"readme": False}}))
    assert sum("README.md" in part["files"] for part in found.parts) == 1 and not any("readme" in p for p in found.parts)


def test_a_part_left_without_a_readme_change_is_named_in_the_notes(git_repo, change):
    found = plan(git_repo, change({**DOCS, "README.md": "# widget\n\nNow with beta.\n"}, {"limits": {"diff_bytes": 1100}}))
    assert files(found)[0] == ["src/alpha.py", "tests/test_alpha.py"] and files(found)[1][0] == "README.md"
    assert any("src/alpha.py" in note and "no README.md change" in note for note in found.notes)
