"""Already there? Whether a PR's changes are on the base, and how much two open PRs share."""
import json

import pytest

from cmem_push import CmemError, config, gitio, proc, triage_landed as landed

LINES = "".join(f"line {n}\n" for n in range(1, 31))


@pytest.fixture
def repo(git_repo):
    git_repo.commit("app.py", LINES, "add app")
    git_repo.git("push", "-q", "origin", "main")
    return git_repo


def pr_branch(repo, number, edits, name=None):
    """A PR head with one commit per edit, pushed as refs/pull/<n>/head; returns its SHA, back on main."""
    repo.git("checkout", "-q", "-b", name or f"pr-{number}", "origin/main")
    for at, (file, content) in enumerate(edits, 1):
        sha = repo.commit(file, content, f"pr {number} commit {at}")
    repo.git("push", "-q", "origin", f"HEAD:refs/pull/{number}/head")
    repo.git("checkout", "-q", "main")
    return sha


def check(repo, number, sha):
    repo.git("push", "-q", "origin", "main")
    repo.git("fetch", "-q", "origin")
    ref = landed.fetch_head(repo.path, number, sha)
    return landed.already_there(repo.path, number, ref, "origin/main")


def changed(first="line 1\n", last="line 30\n"):
    return LINES.replace("line 1\n", first, 1).replace("line 30\n", last, 1)


def test_the_head_is_fetched_by_sha_to_a_hidden_ref_and_never_checked_out(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n"))])
    repo.git("branch", "-D", "pr-7")
    before = repo.git("rev-parse", "HEAD")
    assert landed.fetch_head(repo.path, 7, sha) == "refs/cmem-push/pr/7"
    assert repo.git("rev-parse", "refs/cmem-push/pr/7") == sha
    assert repo.git("rev-parse", "HEAD") == before and repo.git("status", "--porcelain") == ""
    with pytest.raises(gitio.GitError, match="#8"):
        landed.fetch_head(repo.path, 8, "f" * 40)
    with pytest.raises(gitio.GitError, match="another commit"):
        landed.fetch_head(repo.path, 7, "f" * 40)
    assert not gitio.ref_exists(repo.path, "refs/cmem-push/pr/7"), "the ref never stays on a commit GitHub did not name"
    with pytest.raises(gitio.GitError, match="not a full commit id"):
        landed.fetch_head(repo.path, 7, "--upload-pack=evil")


def test_a_squash_merge_is_found_by_the_patch_id_of_the_whole_diff(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n")), ("app.py", changed("LINE ONE\n", "LINE THIRTY\n"))])
    repo.commit("other.txt", "unrelated\n", "something else lands first")
    repo.git("merge", "--squash", "-q", "pr-7")
    repo.git("commit", "-q", "-m", "Shout the first and last lines")
    squash = repo.git("rev-parse", "HEAD")
    found = check(repo, 7, sha)
    assert (found.there, found.how, found.commit) == (True, "patch-id", squash)
    assert "Shout the first and last lines" in found.detail and squash[:7] in found.detail


def test_a_base_commit_named_for_the_pr_is_found_by_its_subject(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n"))])
    squash = repo.commit("app.py", changed("Line One, reworded by the maintainer\n"), "Reword line one (#7)")
    repo.commit("more.txt", "x\n", "Follow-up to another PR (#77)")
    found = check(repo, 7, sha)
    assert (found.there, found.how, found.commit, found.carrier_pr) == (True, "subject", squash, 7)


def test_a_base_commit_named_for_the_pr_that_misses_its_files_does_not_land_it(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n")), ("util.py", "helper\n")])
    named = repo.commit("notes.txt", "nothing to do with app.py\n", "Fix a typo in the notes (#7)")
    found = check(repo, 7, sha)
    assert (found.there, found.how, found.commit) == (False, "", None), found.detail
    assert named[:7] in found.detail and "app.py" in found.detail
    repo.commit("app.py", changed("LINE ONE\n"), "Land half of it (#7)")
    found = check(repo, 7, sha)
    assert not found.there and "util.py" in found.detail, "a commit that carries part of the PR does not land it"


def test_a_pr_that_got_more_commits_after_the_commit_named_for_it_is_not_landed_by_that_commit(repo, monkeypatch):
    """The commit that names the PR is evidence for the work that existed when it was made, not for later work."""
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n"))])
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-02T00:00:00+00:00")
    squash = repo.commit("app.py", changed("Line One, reworded by the maintainer\n"), "Reword line one (#7)")
    assert check(repo, 7, sha).how == "subject"
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-03T00:00:00+00:00")
    repo.git("checkout", "-q", "pr-7")
    later = repo.commit("app.py", changed("LINE ONE\n", "LINE THIRTY\n"), "one more fix, after the landing")
    repo.git("push", "-q", "origin", "HEAD:refs/pull/7/head")
    repo.git("checkout", "-q", "main")
    found = check(repo, 7, later)
    assert (found.there, found.commit) == (False, None), found.detail
    assert squash[:7] in found.detail and "after it" in found.detail


def test_a_head_that_is_an_ancestor_of_the_base_is_there(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n"))])
    repo.git("merge", "-q", "--no-ff", "-m", "Merge the branch", "pr-7")
    found = check(repo, 7, sha)
    assert (found.there, found.how) == (True, "ancestor")


def test_commits_picked_one_by_one_are_found_by_git_cherry(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n")), ("app.py", changed("LINE ONE\n", "LINE THIRTY\n"))])
    repo.commit("other.txt", "unrelated\n", "something else lands first")
    repo.git("cherry-pick", "pr-7~1", "pr-7")
    found = check(repo, 7, sha)
    assert (found.there, found.how, found.applied, found.total) == (True, "cherry", 2, 2)


def test_the_same_end_result_by_another_route_is_found_by_merging_in_memory(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n"))])
    repo.git("checkout", "-q", "main")
    (repo.path / "notes.txt").write_text("landed with other work\n")
    (repo.path / "app.py").write_text(changed("LINE ONE\n"))
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "A bigger change that includes it")
    found = check(repo, 7, sha)
    assert (found.there, found.how) == (True, "merge-tree")


def test_some_commits_applied_is_reported_as_that_with_what_is_left(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n")), ("app.py", changed("LINE ONE\n", "LINE THIRTY\n"))])
    repo.commit("other.txt", "unrelated\n", "something else lands first")
    repo.git("cherry-pick", "pr-7~1")
    found = check(repo, 7, sha)
    assert (found.there, found.applied, found.total, found.left) == (False, 1, 2, ["pr 7 commit 2"])
    assert "1 of 2" in found.detail and "pr 7 commit 2" in found.detail


def test_a_pr_nobody_landed_is_not_there(repo):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n"))])
    repo.commit("other.txt", "unrelated\n", "unrelated work (#70)")
    found = check(repo, 7, sha)
    assert (found.there, found.how, found.commit, found.applied, found.total) == (False, "", None, 0, 1)


def test_base_patch_ids_are_computed_once_and_kept(repo, monkeypatch):
    sha = pr_branch(repo, 7, [("app.py", changed("LINE ONE\n"))])
    repo.commit("other.txt", "unrelated\n", "unrelated work")
    assert not check(repo, 7, sha).there
    kept = json.loads((config.home() / config.channel() / "patch-ids.json").read_text())
    assert repo.git("rev-parse", "origin/main") in kept
    real, asked = proc.run, []

    def counting(cmd, **kwargs):
        asked.append(cmd)
        return real(cmd, **kwargs)

    monkeypatch.setattr(proc, "run", counting)
    landed.already_there(repo.path, 7, "refs/cmem-push/pr/7", "origin/main")
    assert not [cmd for cmd in asked if "--stdin" in str(cmd)], "no base commit is hashed a second time"


def test_overlap_counts_shared_hunks_not_shared_files(repo):
    one = pr_branch(repo, 1, [("app.py", changed("LINE ONE\n"))])
    two = pr_branch(repo, 2, [("app.py", changed(last="LINE THIRTY\n"))])
    same = pr_branch(repo, 3, [("app.py", changed("LINE ONE\n")), ("extra.txt", "more\n")])
    repo.git("fetch", "-q", "origin")
    base = repo.git("rev-parse", "origin/main")
    a, b, c = (landed.hunks(repo.path, base, sha) for sha in (one, two, same))
    assert landed.overlap(a, b) == {"shared": 0, "of": 1}, "two fixes to one file are not duplicates"
    assert landed.overlap(a, c) == {"shared": 1, "of": 1}
    assert landed.overlap(a, set()) == {"shared": 0, "of": 0}
