import json

import pytest

from cmem_push import config, gates


@pytest.fixture
def change(git_repo):
    """change(files, settings) commits files on a branch and returns (cfg, the Change against the base)."""
    def make(files, settings=None, removed=()):
        (git_repo.path / config.FILE).write_text(json.dumps(settings or {}))
        base = git_repo.git("rev-parse", "HEAD")
        git_repo.git("checkout", "-q", "-b", "feat")
        for name in removed:
            git_repo.git("rm", "-q", "--", name)
        for name, content in files.items():
            head = git_repo.commit(name, content, f"change {name}")
        cfg = config.load(git_repo.path)
        return cfg, gates.read(cfg, git_repo.path, base, head)
    return make


def test_read_gives_the_names_the_diff_and_the_size(change, git_repo):
    cfg, found = change({"src/app.py": "x = 1\n", "README.md": "# widget\n\nNow with x.\n"})
    assert set(found.names) == {"src/app.py", "README.md"}
    assert "+x = 1" in found.diff and found.diff.startswith("diff --git ")
    assert found.size.files == 2 and found.size.bytes == sum(found.size.sizes.values()) > 0
    assert found.head == git_repo.git("rev-parse", "HEAD")


def test_a_rename_gives_both_names_so_a_rule_on_the_old_path_still_sees_it(change, git_repo):
    git_repo.commit("old/name.py", "value = 1\nother = 2\nthird = 3\n", "seed")
    git_repo.git("mv", "old/name.py", "moved.py")
    _, found = change({"README.md": "# widget\n\nMoved.\n"})
    assert {"old/name.py", "moved.py"} <= set(found.names)


def test_generated_files_excluded_globs_and_lockfiles_are_left_out_of_the_size(change):
    files = {"dist/app.js": "built\n" * 50, "vendor/lib.py": "v = 1\n", "package-lock.json": "{}\n",
             "src/app.py": "x = 1\n"}
    _, found = change(files, {"paths": {"generated": ["dist/"]}, "limits": {"exclude": ["vendor/**"]}})
    assert list(found.size.sizes) == ["src/app.py"]
    assert set(found.size.left_out) == {"dist/app.js", "vendor/lib.py", "package-lock.json"}


def test_a_small_change_that_touches_the_readme_passes_every_gate(change):
    cfg, found = change({"src/app.py": "x = 1\n", "README.md": "# widget\n\nNow with x.\n"})
    report = gates.run(cfg, found)
    assert report.passed and report.blocking == [] and report.warnings == []
    assert list(report.gates) == list(gates.GATES) and not any(report.gates.values())
    assert "2 files" in report.sections["size"] and "35,000" in report.sections["size"]
    assert report.to_dict()["gates"]["size"] == []


def test_the_size_gate_fails_over_either_limit_and_names_the_setting(change):
    files = {"README.md": "# widget\n\nBig.\n", "a.py": "a = 1\n" * 40, "b.py": "b = 1\n"}
    cfg, found = change(files, {"limits": {"diff_bytes": 200, "files": 2}})
    report = gates.run(cfg, found)
    assert not report.passed and len(report.gates["size"]) == 2
    assert "limits.diff_bytes" in report.gates["size"][0] and "limits.files" in report.gates["size"][1]
    assert report.blocking == report.gates["size"]


def test_a_left_out_file_is_named_in_the_size_section_with_its_reason(change):
    cfg, found = change({"README.md": "# widget\n\nLocked.\n", "yarn.lock": "x\n"})
    assert "yarn.lock (lockfile)" in gates.run(cfg, found).sections["size"]


def test_a_generated_or_forbidden_file_fails_the_paths_gate_with_the_reason(change):
    settings = {"paths": {"generated": ["dist/"],
                          "forbidden": [{"glob": "docs/CHANGELOG.md", "why": "written by the release"}]}}
    cfg, found = change({"README.md": "# w\n", "dist/app.js": "built\n", "docs/CHANGELOG.md": "v2\n"}, settings)
    failures = gates.run(cfg, found).gates["paths"]
    assert len(failures) == 2
    assert any("paths.forbidden" in line and "written by the release" in line for line in failures)
    assert any("paths.generated" in line and "dist/app.js" in line for line in failures)


def test_a_protected_path_is_a_warning_unless_the_author_owns_it_or_the_pr_is_approved(change):
    settings = {"paths": {"protected": [{"glob": "onboarding/**", "why": "owner only", "owners": ["maya"]}]}}
    cfg, found = change({"README.md": "# w\n", "onboarding/step.md": "hi\n"}, settings)
    report = gates.run(cfg, found, author="octo")
    assert report.passed, "an owner can still approve an open PR, so pr warns and stage decides"
    assert len(report.warnings) == 1 and "paths.protected" in report.warnings[0] and "maya" in report.warnings[0]
    assert "onboarding/step.md" in report.sections["protected"]
    assert gates.run(cfg, found, author="Maya").warnings == []
    assert gates.run(cfg, found, author="octo", approved=True).warnings == []


def test_flagged_paths_are_listed_with_their_reason_and_fail_nothing(change):
    settings = {"paths": {"flagged": [{"glob": "src/hosted/**", "why": "hosted-service boundary"}]}}
    cfg, found = change({"README.md": "# w\n", "src/hosted/api.py": "x = 1\n"}, settings)
    report = gates.run(cfg, found)
    assert report.passed and report.sections["flagged"] == "- src/hosted/api.py: hosted-service boundary"


def test_the_readme_gate_fails_without_a_readme_change_and_can_be_switched_off(change, git_repo):
    cfg, found = change({"src/app.py": "x = 1\n"})
    report = gates.run(cfg, found)
    assert not report.passed and "gates.readme" in report.gates["readme"][0]
    (git_repo.path / config.FILE).write_text(json.dumps({"gates": {"readme": False}}))
    assert gates.run(config.load(git_repo.path), found).passed


def test_a_pattern_rule_names_the_rule_the_file_and_the_line(change):
    settings = {"gates": {"patterns": [{"name": "dated model id", "pattern": r"claude-[a-z]+-\d{8}",
                                        "paths": ["src/**"]}]}}
    files = {"README.md": "# w\n\nUses claude-opus-20260101.\n", "src/model.py": "A = 1\nM = 'claude-opus-20260101'\n"}
    cfg, found = change(files, settings)
    failures = gates.run(cfg, found).gates["patterns"]
    assert len(failures) == 1, "the rule is limited to src/, so the README line does not count"
    assert "dated model id" in failures[0] and "src/model.py:2" in failures[0] and "gates.patterns" in failures[0]


def test_a_removed_line_never_trips_a_pattern(change, git_repo):
    git_repo.commit("src/model.py", "M = 'claude-opus-20260101'\n", "seed")
    settings = {"gates": {"patterns": [{"name": "dated model id", "pattern": r"claude-[a-z]+-\d{8}"}]}}
    cfg, found = change({"README.md": "# w\n\nGone.\n"}, settings, removed=["src/model.py"])
    assert gates.run(cfg, found).passed


def test_each_gate_is_timed_through_the_hook_and_a_failing_one_is_marked(change):
    cfg, found = change({"src/app.py": "x = 1\n"})
    seen = []

    class Step:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            seen.append([self.name, "ok"])
            return self

        def __exit__(self, *error):
            return False

        def fail(self, why=""):
            seen[-1][1] = f"failed: {why}"

    gates.run(cfg, found, each=Step)
    assert [name for name, _ in seen] == list(gates.GATES)
    assert dict(seen)["readme"] == "failed: 1 failure" and dict(seen)["size"] == "ok"


KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # built here so this file never holds a line the gate would stop


def test_an_added_secret_fails_the_gate_and_is_never_shown(change):
    cfg, found = change({"README.md": "# w\n\nKeys.\n", "src/settings.py": f"A = 1\nAWS = '{KEY}'\n"})
    report = gates.run(cfg, found)
    assert not report.passed and len(report.gates["secrets"]) == 1
    assert "src/settings.py:2" in report.gates["secrets"][0]
    assert KEY not in json.dumps(report.to_dict()), "the report goes into a PR body and the ledger"


def test_a_secret_in_a_removed_line_is_a_warning_because_the_change_takes_it_out(change, git_repo):
    git_repo.commit("src/settings.py", f"AWS = '{KEY}'\n", "seed")
    cfg, found = change({"README.md": "# w\n\nKey removed.\n", "src/settings.py": "AWS = ''\n"})
    report = gates.run(cfg, found)
    assert report.passed and report.gates["secrets"] == []
    assert len(report.warnings) == 1 and "src/settings.py" in report.warnings[0] and "review" in report.warnings[0]
    assert KEY not in report.warnings[0]


@pytest.mark.parametrize("name, content, rule", [
    ("src/app.py", "x = 1\nbreakpoint()\n", "python debugger"),
    ("src/app.py", "x = 1\n    import pdb; pdb.set_trace()\n", "python debugger"),
    ("src/app.ts", "const x = 1;\n  debugger;\n", "debugger statement"),
    ("src/app.test.ts", "describe.only('x', () => {});\n", "focused test"),
    ("lib/app.rb", "x = 1\nbinding.pry\n", "ruby debugger"),
    ("src/main.rs", "fn main() { dbg!(1); }\n", "dbg! macro"),
    ("notes.txt", "one\n" + "<" * 7 + " HEAD\ntwo\n", "conflict marker"),
])
def test_debug_residue_fails_the_gate_and_names_the_line(change, name, content, rule):
    cfg, found = change({"README.md": "# w\n\nMore.\n", name: content})
    failures = gates.run(cfg, found).gates["debug"]
    assert len(failures) == 1 and rule in failures[0] and f"{name}:" in failures[0] and "gates.debug" in failures[0]


def test_debug_rules_follow_the_language_and_the_gate_can_be_switched_off(change, git_repo):
    files = {"README.md": "# w\n\nCall `breakpoint()` to stop.\nbreakpoint()\n", "docs/debugger.md": "debugger;\n",
             "src/app.py": "def debugger():\n    return 'breakpoint() is a builtin'\n"}
    cfg, found = change(files)
    assert gates.run(cfg, found).passed, "prose about a debugger, and code that only names one, is not residue"
    stopped = gates.read(cfg, git_repo.path, found.base, git_repo.commit("x.py", "breakpoint()\n"))
    assert gates.run(cfg, stopped).gates["debug"]
    (git_repo.path / config.FILE).write_text(json.dumps({"gates": {"debug": False}}))
    assert gates.run(config.load(git_repo.path), stopped).gates["debug"] == []


def test_a_debug_setting_that_is_not_true_or_false_is_a_config_error(change, git_repo):
    cfg, found = change({"README.md": "# w\n\nMore.\n"}, {"gates": {"debug": "no"}})
    with pytest.raises(Exception) as stopped:
        gates.run(cfg, found)
    assert stopped.value.exit_code == 2 and "gates.debug" in str(stopped.value)
