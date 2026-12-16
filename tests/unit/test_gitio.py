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


def test_git_missing_is_blocked_and_never_reads_as_no_repo(git_repo, tmp_path, monkeypatch):
    """Without git nothing is known about the folder: that is exit 3, not the usage error "not a repo"."""
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    for call in (lambda: gitio.root(git_repo.path), lambda: gitio.git(git_repo.path, "status")):
        with pytest.raises(gitio.GitError) as caught:
            call()
        assert str(caught.value) == "git not found" and caught.value.exit_code == 3


def test_head_sha_of_an_annotated_tag_is_the_commit_not_the_tag_object(git_repo):
    commit = git_repo.git("rev-parse", "HEAD")
    git_repo.git("tag", "-a", "v1", "-m", "release")
    assert git_repo.git("rev-parse", "v1") != commit
    assert gitio.head_sha(git_repo.path, "v1") == commit


def test_ancestry_of_a_ref_that_does_not_exist_is_an_error_not_a_no(git_repo):
    """git exits 128 here. Read as "not an ancestor", promote would act on a question nobody answered."""
    with pytest.raises(gitio.GitError) as caught:
        gitio.is_ancestor(git_repo.path, "no-such-ref", "HEAD")
    assert "cannot compare" in str(caught.value) and caught.value.exit_code == 3
    with pytest.raises(gitio.GitError):
        gitio.is_ancestor(git_repo.path, "HEAD", "1" * 40)


def test_a_worktree_of_a_local_branch_is_detached_so_the_branch_stays_free(git_repo, tmp_path):
    git_repo.git("branch", "feat")
    tree = gitio.worktree_add(git_repo.path, tmp_path / "wt", "feat")
    assert gitio.branch(tree) is None
    git_repo.git("checkout", "-q", "feat")  # git refuses this when another work tree holds the branch


def test_fetch_drops_a_branch_that_was_deleted_on_the_remote(git_repo):
    """Config picks staging as the base when origin/staging exists, so a stale one must not linger."""
    assert gitio.ref_exists(git_repo.path, "origin/staging")
    git_repo.git("push", "-q", "origin", "--delete", "staging", cwd=git_repo.path)
    git_repo.git("update-ref", "refs/remotes/origin/staging", "HEAD")  # as if this clone never saw the delete
    gitio.fetch(git_repo.path)
    assert not gitio.ref_exists(git_repo.path, "origin/staging")


def test_push_with_a_lease_stops_a_fast_forward_when_the_remote_moved(git_repo):
    """The remote moved to a commit inside the one being pushed. Without the lease git would just go on."""
    repo = git_repo.path
    seen = gitio.head_sha(repo)
    moved = git_repo.commit("one.txt", "1\n")
    sha = git_repo.commit("two.txt", "2\n")
    git_repo.git("push", "-q", "origin", f"{moved}:refs/heads/main")
    with pytest.raises(gitio.GitError) as caught:
        gitio.push(repo, f"{sha}:refs/heads/main", lease=f"main:{seen}")
    assert "stale info" in str(caught.value)
    assert git_repo.git("ls-remote", "origin", "refs/heads/main").split()[0] == moved


@pytest.mark.parametrize("lease", ["main", "main:", ":{old}", ":"])
def test_a_push_lease_needs_both_the_branch_and_the_sha(git_repo, lease):
    old = gitio.head_sha(git_repo.path)
    sha = git_repo.commit("new.txt", "hello\n")
    with pytest.raises(gitio.GitError) as caught:
        gitio.push(git_repo.path, f"{sha}:refs/heads/main", lease=lease.format(old=old))
    assert 'must be "branch:sha"' in str(caught.value)
    assert git_repo.git("ls-remote", "origin", "refs/heads/main").split()[0] == old


def test_a_lease_on_another_branch_than_the_one_pushed_is_refused(git_repo):
    """git checks a lease only on the branch it names; the branch being pushed would go unguarded."""
    repo = git_repo.path
    old = gitio.head_sha(repo)
    sha = git_repo.commit("new.txt", "hello\n")
    for refspec in (f"{sha}:refs/heads/main", f"{sha}:main"):
        with pytest.raises(gitio.GitError) as caught:
            gitio.push(repo, refspec, lease=f"staging:{old}")
        assert "lease" in str(caught.value) and "main" in str(caught.value)
    assert git_repo.git("ls-remote", "origin", "refs/heads/main").split()[0] == old
    gitio.push(repo, f"{sha}:refs/heads/main", lease=f"refs/heads/main:{old}")
    assert git_repo.git("ls-remote", "origin", "refs/heads/main").split()[0] == sha


def test_a_repo_git_cannot_read_is_not_a_detached_head_or_a_missing_origin(git_repo):
    """A git that fails says nothing about the branch or the remote: both raise, exit 3."""
    (git_repo.path / ".git" / "config").write_text("[broken\n")
    for call in (lambda: gitio.branch(git_repo.path), lambda: gitio.origin_slug(git_repo.path)):
        with pytest.raises(gitio.GitError) as caught:
            call()
        assert caught.value.exit_code == 3 and "bad config" in str(caught.value)


def test_git_missing_is_not_a_detached_head_or_a_missing_origin(git_repo, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    for call in (lambda: gitio.branch(git_repo.path), lambda: gitio.origin_slug(git_repo.path)):
        with pytest.raises(gitio.GitError) as caught:
            call()
        assert str(caught.value) == "git not found" and caught.value.exit_code == 3


@pytest.mark.parametrize("refspec", ["main:--output=leak.txt", "main:-x"])
def test_push_refuses_a_target_git_could_read_as_an_option(git_repo, refspec):
    with pytest.raises(gitio.GitError) as caught:
        gitio.push(git_repo.path, refspec)
    assert "option" in str(caught.value)
    assert refspec.partition(":")[2] not in git_repo.git("ls-remote", "origin")


def test_a_diff_keeps_windows_line_ends(git_repo):
    (git_repo.path / "win.txt").write_bytes(b"one\r\ntwo\r\n")
    git_repo.git("add", "win.txt")
    git_repo.git("commit", "-q", "-m", "windows file")
    text = gitio.diff_text(git_repo.path, "HEAD~1", "HEAD")
    assert "+one\r\n+two\r" in text  # gitio drops only the final line feed of git's output


def test_a_git_that_fails_is_not_read_as_a_ref_that_is_not_there(git_repo, tmp_path):
    """rev-parse exits 1 for a ref that is not there and 128 when it could not look. Only the first is a no."""
    assert gitio.ref_exists(git_repo.path, "HEAD") is True
    assert gitio.ref_exists(git_repo.path, "no-such-branch") is False
    with pytest.raises(gitio.GitError):
        gitio.ref_exists(tmp_path, "HEAD")  # not a repository: git could not answer


def test_a_ref_asked_about_is_checked_like_every_other_name(git_repo):
    for call in (lambda: gitio.head_sha(git_repo.path, "--all"), lambda: gitio.ref_exists(git_repo.path, "--all")):
        with pytest.raises(gitio.GitError) as caught:
            call()
        assert "option" in str(caught.value)


@pytest.mark.parametrize("refspec", ["HEAD:+refs/heads/main", "HEAD:main:staging", "HEAD:"])
def test_a_push_target_that_is_not_one_branch_name_is_refused_before_git_runs(git_repo, refspec):
    """git reads HEAD:+refs/heads/main as a new branch called "+refs/heads/main", not as a forced push."""
    before = git_repo.git("ls-remote", "origin")
    with pytest.raises(gitio.GitError) as caught:
        gitio.push(git_repo.path, refspec)
    assert "refusing" in str(caught.value)
    assert git_repo.git("ls-remote", "origin") == before
