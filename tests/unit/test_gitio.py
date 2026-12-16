import pytest

from cmem_push import gitio


def test_root_from_a_subdirectory(git_repo):
    sub = git_repo.path / "a" / "b"
    sub.mkdir(parents=True)
    assert gitio.root(sub) == git_repo.path


def test_root_outside_a_repo_is_a_usage_error(tmp_path):
    with pytest.raises(gitio.GitError) as caught:
        gitio.root(tmp_path)
    assert caught.value.exit_code == 2 and "not a git repository" in str(caught.value)


def test_root_of_a_path_that_does_not_exist_says_so(tmp_path):
    with pytest.raises(gitio.GitError) as caught:
        gitio.root(tmp_path / "typo")
    assert caught.value.exit_code == 2 and "no such directory" in str(caught.value)


@pytest.mark.parametrize("url, slug", [
    ("https://github.com/acme/widget.git", "acme/widget"),
    ("https://github.com/acme/widget", "acme/widget"),
    ("https://token@github.com/acme/wid.get/", "acme/wid.get"),
    ("git@github.com:acme/widget.git", "acme/widget"),
    ("ssh://git@github.com/acme/widget.git", "acme/widget"),
    ("/tmp/somewhere/origin.git", None),
    ("", None),
])
def test_slug_from_https_and_ssh_urls(url, slug):
    assert gitio.parse_slug(url) == slug


def test_origin_slug_reads_the_configured_url(git_repo):
    assert gitio.origin_slug(git_repo.path) == "acme/widget"


def test_no_origin_remote_is_a_usage_error(git_repo):
    git_repo.git("remote", "remove", "origin")
    with pytest.raises(gitio.GitError) as caught:
        gitio.origin_slug(git_repo.path)
    assert caught.value.exit_code == 2 and "origin" in str(caught.value)


def test_branch_is_none_on_a_detached_head(git_repo):
    assert gitio.branch(git_repo.path) == "main"
    git_repo.git("checkout", "-q", "--detach")
    assert gitio.branch(git_repo.path) is None
    assert gitio.head_sha(git_repo.path) == git_repo.git("rev-parse", "HEAD")


def test_refs_merge_base_ancestry_and_diffs(git_repo):
    repo = git_repo.path
    base = gitio.head_sha(repo)
    git_repo.git("checkout", "-q", "-b", "feat")
    sha = git_repo.commit("new.txt", "hello\n")
    assert gitio.ref_exists(repo, "origin/staging") and not gitio.ref_exists(repo, "origin/nope")
    assert gitio.head_sha(repo, "origin/staging") == base
    assert gitio.merge_base(repo, "origin/staging", "HEAD") == base
    assert gitio.is_ancestor(repo, base, sha) and not gitio.is_ancestor(repo, sha, base)
    assert "+hello" in gitio.diff_text(repo, base, sha)
    assert gitio.diff_names(repo, base, sha) == ["new.txt"]
    assert "1 file changed" in gitio.diff_stat(repo, base, sha)
    assert gitio.diff_names(repo, sha, sha) == []


def test_dirty_sees_untracked_and_modified_files(git_repo):
    assert not gitio.is_dirty(git_repo.path)
    (git_repo.path / "scratch.txt").write_text("x")
    assert gitio.is_dirty(git_repo.path)


def test_worktree_add_and_remove(git_repo, tmp_path):
    tree = gitio.worktree_add(git_repo.path, tmp_path / "wt", "origin/staging")
    assert (tree / "README.md").exists()
    assert gitio.branch(tree) is None
    gitio.worktree_remove(git_repo.path, tree)
    assert not tree.exists()


def test_fetch_and_push(git_repo):
    repo = git_repo.path
    git_repo.git("checkout", "-q", "-b", "feat")
    sha = git_repo.commit("new.txt", "hello\n")
    gitio.push(repo, "HEAD:refs/heads/feat")
    git_repo.git("update-ref", "-d", "refs/remotes/origin/feat")
    gitio.fetch(repo)
    assert gitio.head_sha(repo, "origin/feat") == sha


def test_push_with_a_lease_stops_when_the_branch_moved(git_repo):
    repo = git_repo.path
    old = gitio.head_sha(repo)
    sha = git_repo.commit("new.txt", "hello\n")
    with pytest.raises(gitio.GitError) as caught:
        gitio.push(repo, f"{sha}:refs/heads/main", lease="main:" + "1" * 40)
    assert caught.value.exit_code == 3
    assert git_repo.git("ls-remote", "origin", "refs/heads/main").split()[0] == old
    gitio.push(repo, f"{sha}:refs/heads/main", lease=f"main:{old}")
    assert git_repo.git("ls-remote", "origin", "refs/heads/main").split()[0] == sha


def test_a_failing_git_command_raises_with_its_error(git_repo):
    with pytest.raises(gitio.GitError) as caught:
        gitio.head_sha(git_repo.path, "no-such-ref")
    assert caught.value.exit_code == 3


def test_diff_names_are_the_real_names_even_when_git_would_quote_them(git_repo):
    base = gitio.head_sha(git_repo.path)
    git_repo.commit("café notes.txt", "x\n")
    assert gitio.diff_names(git_repo.path, base, "HEAD") == ["café notes.txt"]


def test_diffs_ignore_the_persons_colour_and_external_diff_settings(git_repo, sandbox):
    base = gitio.head_sha(git_repo.path)
    sha = git_repo.commit("new.txt", "hello\n")
    with open(sandbox / ".gitconfig", "a") as fh:
        fh.write("[color]\n\tui = always\n[diff]\n\texternal = echo\n")
    text, stat = gitio.diff_text(git_repo.path, base, sha), gitio.diff_stat(git_repo.path, base, sha)
    assert "+hello" in text and "\x1b" not in text
    assert "1 file changed" in stat and "\x1b" not in stat


def test_a_diff_with_bytes_that_are_not_utf8_is_still_returned(git_repo):
    base = gitio.head_sha(git_repo.path)
    (git_repo.path / "latin.txt").write_bytes(b"caf\xe9\n")
    git_repo.git("add", "latin.txt")
    git_repo.git("commit", "-m", "latin-1 file")
    assert "+caf" in gitio.diff_text(git_repo.path, base, "HEAD")


def test_a_name_git_would_read_as_an_option_is_refused(git_repo, tmp_path):
    """A branch can be named --output=x. Passed on as it is, git diff would write that file and print nothing."""
    repo = git_repo.path
    for call in (lambda: gitio.diff_text(repo, "--output=leak.txt", "HEAD"),
                 lambda: gitio.diff_stat(repo, "HEAD", "--output=leak.txt"),
                 lambda: gitio.diff_names(repo, "--output=leak.txt", "HEAD"),
                 lambda: gitio.merge_base(repo, "--all", "HEAD"),
                 lambda: gitio.is_ancestor(repo, "--all", "HEAD"),
                 lambda: gitio.worktree_add(repo, tmp_path / "wt", "--force"),
                 lambda: gitio.worktree_remove(repo, "--force"),
                 lambda: gitio.fetch(repo, "origin", "--upload-pack=touch leak.txt"),
                 lambda: gitio.fetch(repo, "--all"),
                 lambda: gitio.push(repo, "--mirror"),
                 lambda: gitio.push(repo, "HEAD:refs/heads/x", remote="--all")):
        with pytest.raises(gitio.GitError) as caught:
            call()
        assert "option" in str(caught.value) and caught.value.exit_code == 3
    assert not (repo / "leak.txt").exists() and not (tmp_path / "wt").exists()


def test_push_never_deletes_or_overwrites_a_branch(git_repo):
    repo = git_repo.path
    before = git_repo.git("ls-remote", "origin")
    git_repo.git("checkout", "-q", "--orphan", "unrelated")
    git_repo.commit("other.txt", "x\n")
    for refspec in (":refs/heads/staging", "+HEAD:refs/heads/main", ""):
        with pytest.raises(gitio.GitError):
            gitio.push(repo, refspec)
    with pytest.raises(gitio.GitError):  # git itself refuses a push that is not a fast-forward
        gitio.push(repo, "HEAD:refs/heads/main")
    assert git_repo.git("ls-remote", "origin") == before


def test_push_with_a_lease_refuses_a_commit_that_does_not_contain_the_old_one(git_repo):
    """A lease lets git replace history. The old commit must be inside the new one, or nothing is pushed."""
    repo = git_repo.path
    old = gitio.head_sha(repo)
    git_repo.git("checkout", "-q", "--orphan", "unrelated")
    sha = git_repo.commit("other.txt", "x\n")
    with pytest.raises(gitio.GitError) as caught:
        gitio.push(repo, f"{sha}:refs/heads/main", lease=f"main:{old}")
    assert "does not contain" in str(caught.value)
    with pytest.raises(gitio.GitError):  # a lease without the sha would trust whatever was fetched last
        gitio.push(repo, f"{sha}:refs/heads/main", lease="main")
    assert git_repo.git("ls-remote", "origin", "refs/heads/main").split()[0] == old


def test_a_repo_git_cannot_read_says_why(git_repo):
    (git_repo.path / ".git" / "config").write_text("[broken\n")
    with pytest.raises(gitio.GitError) as caught:
        gitio.root(git_repo.path)
    assert "bad config" in str(caught.value)


def test_a_folder_that_is_gone_is_not_reported_as_git_missing(git_repo, tmp_path):
    with pytest.raises(gitio.GitError) as caught:
        gitio.git(tmp_path / "gone", "status")
    assert "git not found" not in str(caught.value) and "no such directory" in str(caught.value)
