"""A git that could not run, or broke, is a blocked run (exit 3). It is never read as "the file is not
there", "there is no such commit" or "there is no origin"."""
import json
from types import SimpleNamespace

import pytest

from cmem_push import CmemError, assets, cli, config, gates, gitio, installed, jury, resolve_instructions, resolve_push, splitting
from cmem_push import resolve_tree, triage_verdict
from cmem_push.commands import install, pr
from fakes.install_fakes import land, only_sandbox_agents, tool_repo  # noqa: F401

GONE = gitio.proc.Result(127, "", "git: not found", missing=True)
BROKE = gitio.proc.Result(128, "", "fatal: bad object")
READS = ("cat-file", "show", "ls-tree")  # every way to ask what a commit holds


@pytest.fixture
def break_git(monkeypatch):
    """break_git("show", ...) makes every git call that holds one of these words fail as git itself failing."""
    real = gitio.run

    def switch(*words, result=BROKE):
        monkeypatch.setattr(gitio, "run", lambda repo, *args: result if set(words) & set(map(str, args))
                            else real(repo, *args))
    return switch


def blocked(match=None):
    return pytest.raises(gitio.GitError, match=match)


def test_has_path_and_read_file_tell_what_a_commit_holds(git_repo):
    for name, text in (("src/app.py", "x = 1\n\n\n"), ("a[1]*.txt", "odd\n"), (":(top)x", "magic\n"), ("win.txt", "a\r\n")):
        (git_repo.path / name).parent.mkdir(exist_ok=True)
        (git_repo.path / name).write_bytes(text.encode())
    git_repo.git("add", "-A")
    git_repo.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendored")  # a submodule
    git_repo.git("commit", "-q", "-m", "files")
    (git_repo.path / "only-here.txt").write_text("not in the commit\n")
    repo = git_repo.path
    for there in ("src", "src/", "src/app.py", "./src/app.py", "a[1]*.txt", ":(top)x", "vendored", "", "."):
        assert gitio.has_path(repo, "HEAD", there), there
    for absent in ("only-here.txt", "src/app", "src/app.py/x", "*.txt", "a1.txt", "..", "../x", "src/../../x", "/etc/hosts"):
        assert not gitio.has_path(repo, "HEAD", absent), absent
        assert gitio.read_file(repo, "HEAD", absent) is None, absent
    assert gitio.has_path(repo / "src", "HEAD", "win.txt"), "a path starts at the repo root, wherever git is run"
    assert gitio.read_file(repo, "HEAD", "src/app.py") == "x = 1\n\n\n"
    assert gitio.read_file(repo, "HEAD", "win.txt") == "a\r\n" and gitio.read_file(repo, "HEAD", ":(top)x") == "magic\n"
    assert gitio.read_file(repo, "HEAD", "src") is None and gitio.read_file(repo, "HEAD", "vendored") is None


@pytest.mark.parametrize("result", [GONE, BROKE])
def test_has_path_and_read_file_raise_when_git_could_not_answer(git_repo, tmp_path, break_git, result):
    git_repo.commit("app.py", "x\n")
    for ask in (gitio.has_path, gitio.read_file):
        with blocked() as caught:
            ask(git_repo.path, "no-such-ref", "app.py")
        assert caught.value.exit_code == 3
        with blocked("option"):
            ask(git_repo.path, "--all", "app.py")
    break_git(*READS, result=result)
    for ask in (gitio.has_path, gitio.read_file):
        with blocked() as caught:
            ask(git_repo.path, "HEAD", "app.py")
        assert caught.value.exit_code == 3


def test_a_file_that_is_listed_and_cannot_be_read_is_not_a_missing_file(git_repo, break_git):
    git_repo.commit("app.py", "x\n")
    break_git("cat-file", "show")
    with blocked("app.py"):
        gitio.read_file(git_repo.path, "HEAD", "app.py")


def test_resolve_never_removes_a_generated_file_because_git_could_not_look(git_repo, break_git):
    git_repo.commit("dist/out.js", "built v1\n")
    git_repo.git("push", "-q", "origin", "main")
    git_repo.git("checkout", "-q", "-b", "pr-7")
    head = git_repo.commit("dist/out.js", "edited by hand\n")
    git_repo.git("checkout", "-q", "main")
    break_git(*READS)
    with blocked():
        resolve_tree.prepare(git_repo.path, 7, head, "origin/main", ["dist/**"])
    tree = resolve_tree.where(git_repo.path, 7)
    assert (tree / "dist/out.js").exists() and "D" not in git_repo.git("-C", str(tree), "status", "--porcelain")


def test_resolve_does_not_call_a_pr_up_to_date_when_git_could_not_say(git_repo, break_git):
    git_repo.git("checkout", "-q", "-b", "pr-7")
    head = git_repo.commit("mine.txt", "mine\n")
    git_repo.git("checkout", "-q", "main")
    base = git_repo.commit("other.txt", "x\n")
    break_git("MERGE_HEAD", "MERGE_HEAD^{commit}")
    with blocked():
        resolve_tree.prepare(git_repo.path, 7, head, base, [])


@pytest.mark.parametrize("word", ["merge", "diff"])
def test_a_merge_of_the_authors_push_that_git_could_not_do_is_not_called_a_conflict(git_repo, fake_gh, monkeypatch,
                                                                                   break_git, word):
    git_repo.git("checkout", "-q", "-b", "pr-7")
    theirs = git_repo.commit("extra.txt", "from the author\n")
    git_repo.git("push", "-q", "origin", "HEAD:refs/pull/7/head")
    git_repo.git("checkout", "-q", "main")
    tree = SimpleNamespace(path=gitio.worktree_add(git_repo.path, git_repo.path.parent / "tree", "main"))
    row = {"pr": 7, "branch": "pr-7", "new_head": git_repo.git("rev-parse", "main"), "head": "0" * 40, "notes": [],
           "work": [], "restored": [], "gaps": []}
    fake_gh.rule(r"^pr view 7 ", {"headRefOid": theirs})
    monkeypatch.setattr(resolve_push.gitio, "push", lambda *a, **k: (_ for _ in ()).throw(gitio.GitError("rejected")))
    break_git(word)
    with pytest.raises(CmemError) as caught:
        resolve_push.deliver(git_repo.path, "acme/widget", {"base": "staging", "production": "main"},
                             {"baseRefName": "main"}, row, SimpleNamespace(tree=tree))
    assert "bad object" in str(caught.value) and "conflict" not in str(caught.value) and caught.value.exit_code == 3


@pytest.mark.parametrize("kind, claim", [("path", "src"), ("command", "npm run check"), ("command", "make build")])
def test_a_claim_git_could_not_look_up_is_not_a_claim_the_repo_contradicts(git_repo, break_git, kind, claim):
    assert resolve_instructions.holds(git_repo.path, "HEAD", kind, claim) is False  # looked, and it is not there
    assert resolve_instructions.holds(git_repo.path, "HEAD", "path", "/") is True
    break_git(*READS)
    with blocked():
        resolve_instructions.holds(git_repo.path, "HEAD", kind, claim)


@pytest.mark.parametrize("names", [["src/a.py", "src/b.py"], ["README.md", "src/a.py"]])
def test_a_split_stops_when_git_could_not_read_a_changed_file(git_repo, break_git, names):
    (git_repo.path / config.FILE).write_text("{}")
    git_repo.commit("README.md", "# before\n")
    base = git_repo.git("rev-parse", "HEAD")
    for name in names:
        git_repo.commit(name, "import os\n\nx = 1\n")
    cfg = config.load(git_repo.path)
    change = gates.read(cfg, git_repo.path, base, git_repo.git("rev-parse", "HEAD"))
    assert splitting.plan(cfg, git_repo.path, change, propose=None).parts
    break_git(*READS)
    with blocked():
        splitting.plan(cfg, git_repo.path, change, propose=None)


def test_a_rule_file_git_could_not_read_is_not_left_out_of_the_brief(git_repo, break_git):
    git_repo.commit("AGENTS.md", "Run make test.\n")
    cfg = config.load(git_repo.path)
    assert "Run make test." in triage_verdict.repo_rules(git_repo.path, "main", cfg, jury.Run())
    break_git(*READS)
    with blocked():
        triage_verdict.repo_rules(git_repo.path, "main", cfg, jury.Run())


def ran(capsys, *args):
    capsys.readouterr()
    code = cli.main([*map(str, args), "--json"])
    return code, json.loads(capsys.readouterr().out)


def test_an_update_git_could_not_check_does_not_say_the_channel_is_not_this_tool(tool_repo, capsys, break_git):  # noqa: F811
    assert ran(capsys, "install", "--channel", "staging", "--source", tool_repo.url)[0] == 0
    land(tool_repo, "staging")
    break_git(*READS)
    code, out = ran(capsys, "install", "--channel", "staging")
    assert code == 3 and "bad object" in out["error"] and "not a cmem-push checkout" not in out["error"]


def test_a_source_git_could_not_read_is_not_replaced_by_this_folder(tool_repo, monkeypatch, tmp_path, break_git):  # noqa: F811
    monkeypatch.setattr(assets, "ROOT", tool_repo.path)
    assert install._source("", installed.Made(), tmp_path / "none") == tool_repo.url
    break_git("remote.origin.url")
    with blocked("origin"):
        install._source("", installed.Made(), tmp_path / "none")
    break_git()
    tool_repo.git("remote", "remove", "origin")
    assert install._source("", installed.Made(), tmp_path / "none") == str(tool_repo.path), "a tool with no origin is its own source"


@pytest.mark.parametrize("word", ["remote.origin.url", "--verify"])
def test_a_command_stops_when_git_could_not_read_the_origin_or_the_commit(git_repo, capsys, break_git, word):
    (git_repo.path / config.FILE).write_text('{"base": "main"}')
    break_git(word)
    assert ran(capsys, "pr", "--check", "--repo", git_repo.path)[0] == 3


def test_a_head_whose_commit_is_missing_is_not_read_as_a_repo_with_no_commit(git_repo, monkeypatch):
    seen = {}
    monkeypatch.setattr(pr, "run", lambda args: seen.update(sha=args.sha) or 0)
    sha = git_repo.git("rev-parse", "HEAD")
    (git_repo.path / ".git" / "objects" / sha[:2] / sha[2:]).unlink()
    (git_repo.path / config.FILE).write_text('{"base": "main"}')
    assert cli.main(["pr", "--check", "--repo", str(git_repo.path)]) == 0
    assert seen == {"sha": sha}, "the command gets the id, and its own git calls then fail loudly"


def test_init_does_not_guess_the_production_branch_or_the_tools_repo(git_repo, capsys, monkeypatch, break_git):
    monkeypatch.setattr(assets, "checkout", lambda: git_repo.path)
    break_git("symbolic-ref")
    monkeypatch.setattr(gitio, "branch", lambda repo: "main")  # only the question about origin/HEAD fails
    code, out = ran(capsys, "init", "--repo", git_repo.path, "--no-workflows")
    assert code == 3 and not (git_repo.path / config.FILE).exists(), out


def target(git_repo, base):
    cfg = SimpleNamespace(base="main", production="main")
    args = SimpleNamespace(repo=git_repo.path, config=cfg, check=False, slug="acme/widget", head="", base=base,
                           branch="feat", sha=git_repo.git("rev-parse", "HEAD"))
    return pr.resolve(args)


def test_a_base_that_could_not_be_fetched_is_blocked_and_one_origin_does_not_have_is_a_usage_error(git_repo, fake_gh):
    fake_gh.rule(r"^pr list ", [])
    with pytest.raises(CmemError) as caught:
        target(git_repo, "nope")
    assert caught.value.exit_code == 2 and "origin/nope is not known here" in str(caught.value)
    git_repo.git("update-ref", "-d", "refs/remotes/origin/staging")
    git_repo.origin.rename(git_repo.origin.with_name("moved.git"))  # origin cannot be reached
    with pytest.raises(CmemError) as caught:
        target(git_repo, "staging")
    assert caught.value.exit_code == 3, str(caught.value)
