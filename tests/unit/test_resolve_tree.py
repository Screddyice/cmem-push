"""resolve's worktree: the PR head with the base merged in by a merge commit, generated files restored."""
import pytest

from cmem_push import gitio, resolve_tree as rt
from fakes.pr_fakes import pr_world  # noqa: F401

LINES = "".join(f"line {n}\n" for n in range(1, 31))


@pytest.fixture
def world(pr_world):
    repo = pr_world.repo
    repo.commit("app.py", LINES, "add app")
    repo.commit("dist/out.js", "built v1\n", "build")
    repo.git("push", "-q", "origin", "main")
    return pr_world


def land(world, name, content, message="base moves"):
    world.repo.commit(name, content, message)
    world.repo.git("push", "-q", "origin", "main")
    world.repo.git("fetch", "-q", "origin")
    return world.repo.git("rev-parse", "origin/main")


def prepare(world, pr, generated=()):
    repo = world.repo
    repo.git("fetch", "-q", "origin")
    return rt.prepare(repo.path, pr["number"], pr["headRefOid"], repo.git("rev-parse", "origin/main"), generated)


def git(tree, *args):
    return gitio.git(tree.path, *args)


def test_the_base_is_merged_in_with_a_merge_commit_and_the_authors_commits_are_kept(world):
    pr = world.pr(7, [("app.py", LINES.replace("line 1\n", "LINE ONE\n", 1))])
    base = land(world, "other.txt", "x\n")
    tree = prepare(world, pr)
    assert tree.conflicts == [] and tree.merge == git(tree, "rev-parse", "HEAD") and not tree.up_to_date
    assert git(tree, "rev-list", "--parents", "-1", "HEAD").split() == [tree.merge, pr["headRefOid"], base]
    assert (tree.path / "other.txt").read_text() == "x\n" and "LINE ONE" in (tree.path / "app.py").read_text()
    assert world.repo.git("status", "--porcelain") == "" and world.repo.git("branch", "--show-current") == "main"
    assert world.repo.git("rev-parse", "pr-7") == pr["headRefOid"], "the PR branch itself is not moved"


def test_a_branch_that_already_has_the_base_gets_no_merge_commit(world):
    pr = world.pr(7, [("a.txt", "a\n")])
    tree = prepare(world, pr)
    assert (tree.up_to_date, tree.merge, tree.conflicts) == (True, None, [])
    assert git(tree, "rev-parse", "HEAD") == pr["headRefOid"]


def test_a_conflict_is_left_open_with_its_hunks_and_what_git_merged_on_its_own(world):
    pr = world.pr(7, [("app.py", LINES.replace("line 1\n", "LINE ONE\n", 1)), ("mine.txt", "mine\n")])
    land(world, "app.py", LINES.replace("line 1\n", "line one, reworded\n", 1).replace("line 30\n", "line thirty\n", 1),
         "Reword the first and last lines")
    land(world, "theirs.txt", "theirs\n")
    tree = prepare(world, pr)
    assert tree.conflicts == ["app.py"] and tree.merge is None and (tree.path / ".git").exists()
    assert set(tree.auto) >= {"mine.txt", "theirs.txt"} and "app.py" not in tree.auto
    hunks = rt.conflict_hunks(tree)
    assert "### app.py" in hunks and "<<<<<<<" in hunks and "LINE ONE" in hunks and "line one, reworded" in hunks
    assert "line 15" not in hunks, "only the conflicted region and a few lines around it are shown"
    touched = rt.base_commits(world.repo.path, pr["headRefOid"], tree.base, tree.conflicts)
    assert "Reword the first and last lines" in touched and "base moves" not in touched
    (tree.path / "app.py").write_text(LINES.replace("line 1\n", "LINE ONE, reworded\n", 1))
    rt.conclude(tree)
    assert tree.conflicts == [] and git(tree, "rev-list", "--parents", "-1", "HEAD").split()[1:] == [pr["headRefOid"], tree.base]
    assert tree.merge == git(tree, "rev-parse", "HEAD")


def test_concluding_with_a_conflict_still_open_is_refused(world):
    pr = world.pr(7, [("app.py", LINES.replace("line 1\n", "LINE ONE\n", 1))])
    land(world, "app.py", LINES.replace("line 1\n", "line one, reworded\n", 1))
    tree = prepare(world, pr)
    with pytest.raises(gitio.GitError, match="conflict markers"):
        rt.conclude(tree)
    assert tree.merge is None


def test_generated_files_are_restored_from_the_base_in_one_commit_and_the_edit_becomes_a_gap(world):
    pr = world.pr(7, [("src/app.ts", "source\n"), ("dist/out.js", "built by the PR\n"), ("dist/new.js", "added\n")])
    land(world, "other.txt", "x\n")
    tree = prepare(world, pr, generated=["dist/**"])
    assert (tree.path / "dist/out.js").read_text() == "built v1\n" and not (tree.path / "dist/new.js").exists()
    assert (tree.path / "src/app.ts").read_text() == "source\n"
    assert tree.restored == ["dist/new.js", "dist/out.js"]
    assert git(tree, "log", "--format=%s", f"{tree.merge}..HEAD").splitlines() == ["Restore generated files from the base"]
    assert git(tree, "diff", "--name-only", tree.merge, "HEAD").splitlines() == ["dist/new.js", "dist/out.js"]
    assert len(tree.gaps) == 2 and "dist/out.js" in tree.gaps[1] and "its source" in tree.gaps[1]
    assert git(tree, "status", "--porcelain") == ""


def test_a_conflict_in_a_generated_file_takes_the_base_without_a_model(world):
    pr = world.pr(7, [("dist/out.js", "built by the PR\n"), ("a.txt", "a\n")])
    land(world, "dist/out.js", "built v2\n", "rebuild")
    tree = prepare(world, pr, generated=["dist/**"])
    assert tree.conflicts == [] and tree.merge and (tree.path / "dist/out.js").read_text() == "built v2\n"
    assert tree.restored == ["dist/out.js"] and git(tree, "status", "--porcelain") == ""


def test_an_old_worktree_is_replaced_and_a_bad_merge_is_an_error(world):
    pr = world.pr(7, [("a.txt", "a\n")])
    first = prepare(world, pr)
    (first.path / "junk.txt").write_text("left over\n")
    again = prepare(world, pr)
    assert again.path == first.path and not (again.path / "junk.txt").exists()
    with pytest.raises(gitio.GitError):
        rt.prepare(world.repo.path, 7, pr["headRefOid"], "f" * 40, [])
