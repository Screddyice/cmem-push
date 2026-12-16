import json
from types import SimpleNamespace

import pytest

from cmem_push import config, gates, proof, splitting

BODY = "x = 1\n" * 40
CHECK = 'if [ -e src/alpha.py ] && [ ! -e src/beta.py ]; then echo "alpha needs beta"; exit 1; fi\n'
THREE = {"src/alpha.py": BODY, "src/beta.py": BODY, "src/gamma.py": BODY}
LAST = [proof.Ran("test", "sh check.sh", "ok", 0, 1.0, "the whole change passed\n")]


@pytest.fixture
def args():
    return SimpleNamespace(detail={})


@pytest.fixture
def made(git_repo, sandbox):
    """made(files, test, ...) -> (cfg, change, plan) for a branch feat, one file to a part."""
    def make(files=THREE, test="true", seed=None, removed=(), limit=500, **commands):
        settings = {"limits": {"diff_bytes": limit}, "commands": {"test": test, "lint": "", "e2e": "", **commands}}
        (git_repo.path / config.FILE).write_text(json.dumps(settings))
        for name, content in {"check.sh": CHECK, **(seed or {})}.items():
            base = git_repo.commit(name, content, "base")
        git_repo.git("checkout", "-q", "-B", "feat")
        for name in removed:
            git_repo.git("rm", "-q", "--", name)
        for name, content in files.items():
            head = git_repo.commit(name, content, "change")
        cfg = config.load(git_repo.path)
        change = gates.read(cfg, git_repo.path, base, head)
        return cfg, change, splitting.plan(cfg, git_repo.path, change, needs_tests=False, propose=None)
    return make


def build(args, git_repo, found, **more):
    cfg, change, plan = found
    return splitting.build(args, cfg, git_repo.path, change, plan, "feat", "Add three modules", LAST, **more)


def tree(git_repo, commit):
    return sorted(git_repo.git("ls-tree", "-r", "--name-only", commit).splitlines())


def test_each_part_is_a_commit_holding_the_base_and_the_parts_so_far(args, git_repo, made):
    found = made()
    parts = build(args, git_repo, found)
    assert [(p.number, p.branch, p.files) for p in parts] == [
        (1, "feat-part-1", ["src/alpha.py"]), (2, "feat-part-2", ["src/beta.py"]), (3, "feat-part-3", ["src/gamma.py"])]
    assert tree(git_repo, parts[0].commit) == ["README.md", "check.sh", "src/alpha.py"]
    assert tree(git_repo, parts[1].commit) == ["README.md", "check.sh", "src/alpha.py", "src/beta.py"]
    assert git_repo.git("rev-parse", parts[2].commit + "^{tree}") == git_repo.git("rev-parse", "feat^{tree}")
    assert [p.parent for p in parts] == [found[1].base, parts[0].commit, parts[1].commit]
    assert git_repo.git("rev-parse", parts[1].commit + "^") == parts[0].commit
    assert git_repo.git("diff", "--name-only", parts[0].commit, parts[1].commit) == "src/beta.py"
    assert "Add three modules (part 2 of 3)" in git_repo.git("log", "-1", "--format=%B", parts[1].commit)
    assert all(p.bytes <= 500 and not p.over for p in parts)
    assert git_repo.git("status", "--porcelain") == "?? .cmem-push.json", "the folder you work in is not touched"


def test_changed_and_deleted_files_land_in_their_own_part(args, git_repo, made):
    found = made({"src/alpha.py": "y = 2\n" * 40, "src/beta.py": BODY}, seed={"src/alpha.py": BODY, "src/old.py": "z = 3\n" * 40},
                 removed=["src/old.py"])
    parts = build(args, git_repo, found)
    assert [p.files for p in parts] == [["src/alpha.py"], ["src/beta.py"], ["src/old.py"]]
    assert git_repo.git("show", f"{parts[0].commit}:src/alpha.py").startswith("y = 2")
    assert "src/old.py" in tree(git_repo, parts[1].commit) and "src/old.py" not in tree(git_repo, parts[2].commit)


def test_every_part_but_the_last_is_proven_in_a_clean_tree_without_e2e(args, git_repo, made, sandbox):
    count = sandbox / "runs"
    parts = build(args, git_repo, made(test=f"ls src >> {count}", e2e=f"echo e2e >> {count}"))
    assert count.read_text().split() == ["alpha.py", "alpha.py", "beta.py"], "parts 1 and 2 ran; the last is the whole change"
    assert parts[2].ran == LAST and [r.name for r in parts[0].ran] == ["lint", "typecheck", "test"]
    assert [s["name"] for s in args.detail["steps"] if s["outcome"] == "ok"] == ["part-1:test", "part-2:test"]


def test_a_part_that_does_not_pass_on_its_own_is_joined_to_the_next(args, git_repo, made):
    found = made(test="sh check.sh")
    parts = build(args, git_repo, found)
    assert [p.files for p in parts] == [["src/alpha.py", "src/beta.py"], ["src/gamma.py"]]
    assert parts[0].over and parts[0].bytes > 500 and tree(git_repo, parts[0].commit)[-2:] == ["src/alpha.py", "src/beta.py"]
    assert any("src/alpha.py" in note and "joined" in note and "alpha needs beta" in note for note in found[2].notes)
    assert [(s["name"], s["outcome"]) for s in args.detail["steps"] if s["name"].endswith(":test")] == [
        ("part-1:test", "failed"), ("part-1:test", "ok")]


def test_when_no_part_passes_alone_the_stack_is_one_part(args, git_repo, made):
    parts = build(args, git_repo, made(test="test -e src/gamma.py"))
    assert len(parts) == 1 and parts[0].files == sorted(THREE) and parts[0].ran == LAST
    assert git_repo.git("rev-parse", parts[0].commit + "^{tree}") == git_repo.git("rev-parse", "feat^{tree}")


def test_a_part_that_cannot_be_checked_blocks_the_split(args, git_repo, made):
    with pytest.raises(Exception) as stopped:
        build(args, git_repo, made(test="no-such-test-runner"))
    assert stopped.value.exit_code == 3 and "part 1" in str(stopped.value)


def test_a_judge_is_made_for_each_part(args, git_repo, made):
    def forgiving(folder):
        def judge(ran):
            ran.outcome, ran.why = "ok", f"forgiven in {folder.name}"
        return {"test": judge}

    parts = build(args, git_repo, made(test="sh check.sh"), judges_for=forgiving)
    assert len(parts) == 3 and parts[0].ran[2].why.startswith("forgiven in ")


def test_building_again_reuses_what_is_on_origin_and_never_needs_a_forced_push(args, git_repo, made):
    first = build(args, git_repo, made())
    for part in first:
        git_repo.git("push", "-q", "origin", f"{part.commit}:refs/heads/{part.branch}")
    again = build(args, git_repo, _same(git_repo))
    assert [p.commit for p in again] == [p.commit for p in first], "nothing changed, so nothing new is made"
    git_repo.commit("src/beta.py", "x = 2\n" * 40, "a fix after review")
    cfg = config.load(git_repo.path)
    change = gates.read(cfg, git_repo.path, first[0].parent, git_repo.git("rev-parse", "HEAD"))
    later = splitting.build(args, cfg, git_repo.path, change, splitting.plan(cfg, git_repo.path, change, needs_tests=False,
                            propose=None), "feat", "Add three modules", LAST)
    assert later[0].commit == first[0].commit and later[1].commit != first[1].commit
    for old, new in zip(first[1:], later[1:]):
        git_repo.git("merge-base", "--is-ancestor", old.commit, new.commit)  # raises when the push would not be a fast-forward
    assert later[2].parent == later[1].commit and git_repo.git("diff", "--name-only", later[1].commit, later[2].commit) == "src/gamma.py"


def _same(git_repo):
    cfg = config.load(git_repo.path)
    change = gates.read(cfg, git_repo.path, git_repo.git("merge-base", "main", "feat"), git_repo.git("rev-parse", "feat"))
    return cfg, change, splitting.plan(cfg, git_repo.path, change, needs_tests=False, propose=None)


def test_a_part_branch_this_copy_has_never_seen_is_fetched_before_it_is_built_on(args, git_repo, made, tmp_path):
    first = build(args, git_repo, made())
    git_repo.git("push", "-q", "origin", "feat", *(f"{part.commit}:refs/heads/{part.branch}" for part in first))
    other = tmp_path / "another-machine"
    git_repo.git("clone", "-q", "--no-local", "--single-branch", "--branch", "feat", git_repo.url, other)
    (other / config.FILE).write_text((git_repo.path / config.FILE).read_text())
    cfg = config.load(other)
    change = gates.read(cfg, other, first[0].parent, git_repo.git("rev-parse", "feat"))
    again = splitting.build(args, cfg, other, change, splitting.plan(cfg, other, change, needs_tests=False, propose=None),
                            "feat", "Add three modules", LAST)
    assert [part.commit for part in again] == [part.commit for part in first]


def test_commits_made_by_hand_on_a_part_branch_are_never_dropped(args, git_repo, made):
    made()
    git_repo.commit("src/alpha.py", BODY + "x = 3\n", "a second commit, so no part is one commit of the branch")
    first = build(args, git_repo, _same(git_repo))
    git_repo.git("push", "-q", "origin", *(f"{part.commit}:refs/heads/{part.branch}" for part in first))
    git_repo.git("checkout", "-q", "--detach", first[1].commit)
    fix = git_repo.commit("src/beta.py", "x = 2\n" * 40, "Fix beta straight on the part branch")
    git_repo.git("push", "-q", "origin", "HEAD:refs/heads/feat-part-2")
    git_repo.git("checkout", "-q", "feat")
    with pytest.raises(Exception) as stopped:
        build(args, git_repo, _same(git_repo))
    assert stopped.value.exit_code == 3 and "Fix beta straight on the part branch" in str(stopped.value)
    assert f"git cherry-pick {first[1].commit[:12]}..origin/feat-part-2" in str(stopped.value)
    assert args.detail["steps"][-1]["name"] == "part-2:test", "it stopped before any part was run again"
    git_repo.git("cherry-pick", fix)
    again = build(args, git_repo, _same(git_repo))
    assert git_repo.git("show", f"{again[1].commit}:src/beta.py").startswith("x = 2"), "the fix is in the stack now"
    git_repo.git("merge-base", "--is-ancestor", fix, again[1].commit)


def test_each_part_holds_the_readme_as_it_reads_after_that_part(args, git_repo, made):
    after = "# widget\n\n## Alpha\n\nalpha sorts.\n\n## Beta\n\nbeta prints.\n\n## Gamma\n\ngamma stops.\n"
    found = made({**THREE, "README.md": after}, test="sh check.sh", limit=800)  # alpha does not pass without beta
    parts = build(args, git_repo, found)
    assert [p.files for p in parts] == [["README.md", "src/alpha.py", "src/beta.py"], ["README.md", "src/gamma.py"]]
    first = git_repo.git("show", f"{parts[0].commit}:README.md")
    assert "alpha sorts" in first and "beta prints" in first and "gamma" not in first, "a joined part has both parts' words"
    assert git_repo.git("rev-parse", parts[1].commit + "^{tree}") == git_repo.git("rev-parse", "feat^{tree}")
    shown = git_repo.git("diff", "--unified=3", parts[0].commit, parts[1].commit)
    assert parts[1].count == 2 and parts[1].bytes == len(shown) + 1, "the size is measured, not estimated"
    assert git_repo.git("status", "--porcelain") == "?? .cmem-push.json"


def on_origin(git_repo, parts):
    git_repo.git("push", "-q", "origin", *(f"{part.commit}:refs/heads/{part.branch}" for part in parts))


def test_a_part_that_was_brought_up_to_date_with_the_base_is_never_built_behind_it(args, git_repo, made):
    """Someone pressed "Update branch" on a part, so it holds a base commit the change does not. A new
    commit on top of it without that commit's files would take them out of the base when it is merged."""
    on_origin(git_repo, build(args, git_repo, made()))
    git_repo.git("checkout", "-q", "main")
    git_repo.commit("other.txt", "landed meanwhile\n", "Someone else's change")
    git_repo.git("push", "-q", "origin", "main")
    git_repo.git("fetch", "-q", "origin")
    second = git_repo.git("ls-remote", "origin", "refs/heads/feat-part-2").split()[0]
    git_repo.git("checkout", "-q", "--detach", second)
    git_repo.git("merge", "-q", "-m", "Merge branch 'main' into feat-part-2", "origin/main")
    git_repo.git("push", "-q", "origin", "HEAD:refs/heads/feat-part-2")
    git_repo.git("checkout", "-q", "feat")
    with pytest.raises(Exception) as stopped:
        build(args, git_repo, _same(git_repo), base="origin/main")
    assert stopped.value.exit_code == 3 and "feat-part-2" in str(stopped.value)
    assert "git merge origin/main" in str(stopped.value), "the next step is named"
    git_repo.git("merge", "-q", "-m", "Merge main", "origin/main")
    again = build(args, git_repo, _same(git_repo), base="origin/main")
    assert all("other.txt" in tree(git_repo, part.commit) for part in again), "and a base commit is not one made by hand"
    assert again[0].parent == git_repo.git("rev-parse", "origin/main")
