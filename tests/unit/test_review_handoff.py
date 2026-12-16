"""handoff.py: a pull request of ours over the size limit goes to `pr --split`, and its parts are reviewed."""
import json
import sys
import types

import pytest

from cmem_push import cli, handoff, proc, pullreview
from fakes.model_fakes import APPROVE, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401

OURS = {"isCrossRepository": False, "headRefName": "feat/retry"}


@pytest.fixture
def pr_command(monkeypatch):
    """Whether this build has the pr command: use(True) puts a stand-in module there, use(False) takes it away."""
    def use(there):
        module = types.ModuleType("cmem_push.commands.pr")
        module.register = lambda subparsers: None
        monkeypatch.setitem(sys.modules, "cmem_push.commands.pr", module if there else None)
    return use


@pytest.fixture
def splitter(monkeypatch):
    """Stand in for the `cmem-push pr --split` process: record how it was run, answer what the test says."""
    ran, real = [], proc.run

    def answer(code=0, parts=(21, 22), **more):
        def run(cmd, **kwargs):
            if "pr" not in cmd[:4]:
                return real(cmd, **kwargs)
            tree = cmd[cmd.index("--repo") + 1]
            ran.append({"cmd": cmd, "branch": real(["git", "branch", "--show-current"], cwd=tree).out.strip(),
                        "head": real(["git", "rev-parse", "HEAD"], cwd=tree).out.strip(), "tree": tree})
            out = {"command": "pr", "split": {"parts": [{"number": n + 1, "branch": f"feat/retry-part-{n + 1}",
                                                         "pull_request": {"number": number}}
                                                        for n, number in enumerate(parts)]} if parts else None, **more}
            return proc.Result(code, json.dumps(out), "")
        monkeypatch.setattr(handoff.proc, "run", run)
        return ran
    return answer


def args_for(scene, branch="main"):
    return types.SimpleNamespace(repo=scene.repo.path, slug="acme/widget", branch=branch,
                                 sha=scene.repo.git("rev-parse", "HEAD"))


def test_only_a_branch_this_tool_may_push_to_is_handed_over(scene):
    full = pullreview.Options(publish=True, mode="full")
    assert handoff.wanted(OURS, full)
    assert not handoff.wanted({**OURS, "isCrossRepository": True}, full), "a contributor's branch is reviewed in pieces"
    assert not handoff.wanted(OURS, pullreview.Options(publish=False, mode="full")), "--no-publish opens no pull request"
    assert not handoff.wanted(OURS, pullreview.Options(publish=False, mode="advisory"))


def test_a_build_without_the_pr_command_says_so_and_runs_nothing(scene, pr_command, splitter):
    pr_command(False)
    ran = splitter()
    sha = scene.head()
    made = handoff.split(args_for(scene), {**OURS, "headRefOid": sha})
    assert (made.parts, made.why, ran) == ([], "`pr --split` is not in this build", [])


def test_the_split_runs_in_a_work_tree_of_the_pr_branch_and_gives_the_parts(scene, pr_command, splitter):
    pr_command(True)
    ran = splitter()
    sha = scene.head()
    scene.repo.git("checkout", "-q", "--detach", "origin/staging")
    scene.repo.git("branch", "-D", "feat/retry")
    made = handoff.split(args_for(scene, branch=""), {**OURS, "headRefOid": sha})
    assert (made.parts, made.why) == ([21, 22], "")
    run, = ran
    assert run["cmd"][1:5] == ["-m", "cmem_push", "pr", "--split"] and run["cmd"][-1] == "--json"
    assert (run["branch"], run["head"]) == ("feat/retry", sha) and run["tree"] != str(scene.repo.path)
    assert "cmem-split" not in scene.repo.git("worktree", "list"), "the work tree is removed"
    assert scene.repo.git("branch", "--list", "feat/retry") == "", "and so is the local branch this run made"


def test_the_checked_out_branch_is_split_where_it_is_and_a_local_branch_elsewhere_is_left_alone(scene, pr_command, splitter):
    pr_command(True)
    ran = splitter()
    sha = scene.head()
    assert handoff.split(args_for(scene, branch="feat/retry"), {**OURS, "headRefOid": sha}).parts == [21, 22]
    assert ran[0]["tree"] == str(scene.repo.path)
    scene.repo.commit("local.py", "not pushed\n")
    scene.repo.git("checkout", "-q", "--detach")
    made = handoff.split(args_for(scene, branch=""), {**OURS, "headRefOid": sha})
    assert made.parts == [] and made.why == "the local branch feat/retry is not at the pull request's head"
    assert len(ran) == 1 and scene.repo.git("branch", "--list", "feat/retry") != ""


def test_a_checked_out_branch_that_moved_while_the_review_ran_is_not_split_where_it_is(scene, pr_command, splitter):
    """args holds the branch and commit the run started on: the folder can be somewhere else by now."""
    pr_command(True)
    ran = splitter()
    sha = scene.head()
    args = args_for(scene, branch="feat/retry")
    scene.repo.commit("local.py", "not pushed\n")
    made = handoff.split(args, {**OURS, "headRefOid": sha})
    assert made.parts == [] and made.why == "the local branch feat/retry is not at the pull request's head" and ran == []
    scene.repo.git("reset", "-q", "--hard", sha)
    scene.repo.git("checkout", "-q", "--detach", "origin/staging")  # now the folder is on something else
    assert handoff.split(args, {**OURS, "headRefOid": sha}).parts == [21, 22]
    assert (ran[0]["branch"], ran[0]["head"]) == ("feat/retry", sha) and ran[0]["tree"] != str(scene.repo.path)


def test_a_branch_another_work_tree_has_checked_out_at_the_head_is_still_split(scene, pr_command, splitter, tmp_path):
    pr_command(True)
    ran = splitter()
    sha = scene.head()
    scene.repo.git("checkout", "-q", "--detach", "origin/staging")
    scene.repo.git("worktree", "add", "-q", str(tmp_path / "other"), "feat/retry")  # a person's own work tree
    made = handoff.split(args_for(scene, branch=""), {**OURS, "headRefOid": sha})
    assert (made.parts, made.why) == ([21, 22], "")
    run, = ran
    assert (run["branch"], run["head"]) == ("feat/retry", sha) and run["tree"] != str(tmp_path / "other")
    assert "cmem-split" not in scene.repo.git("worktree", "list"), "the work tree this run made is removed"
    assert (tmp_path / "other").is_dir() and scene.repo.git("rev-parse", "refs/heads/feat/retry") == sha, \
        "the other work tree and the branch are left as they were"


@pytest.mark.parametrize("name, oid", [("--detach", None), ("-x", None), ("feat/new", "--orphan")])
def test_a_branch_or_head_git_would_read_as_an_option_is_refused_and_runs_nothing(scene, pr_command, splitter, name, oid):
    pr_command(True)
    ran = splitter()
    sha = scene.head()
    if not oid:
        scene.repo.git("update-ref", f"refs/heads/{name}", sha)  # git lets a ref be named like an option
    scene.repo.git("checkout", "-q", "--detach", "origin/staging")
    made = handoff.split(args_for(scene, branch=""), {**OURS, "headRefName": name, "headRefOid": oid or sha})
    assert made.parts == [] and "git would read it as an option" in made.why and ran == []
    assert "cmem-split" not in scene.repo.git("worktree", "list")


@pytest.mark.parametrize("answer, why", [
    ({"code": 1, "parts": (), "error": "the tests fail on part 2"}, "`pr --split` ended with exit 1: the tests fail on part 2"),
    ({"code": 0, "parts": ()}, "`pr --split` made no stack: the change could not be split into parts that pass on their own"),
    ({"code": 0, "parts": (21, None)}, "`pr --split` opened no pull request for part 2"),
])
def test_a_split_that_did_not_make_a_stack_says_why(scene, pr_command, splitter, answer, why):
    pr_command(True)
    splitter(**answer)
    sha = scene.head()
    made = handoff.split(args_for(scene, branch="feat/retry"), {**OURS, "headRefOid": sha})
    assert (made.parts, made.why) == ([], why)


def big(scene, **more):
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"limits": {"diff_bytes": 3000, "piece_bytes": 2000}}))
    for name in ("alpha.py", "beta.py"):
        scene.repo.commit(name, "".join(f"line_{n} = '{'x' * 40}'\n" for n in range(40)))
    return scene.at(**more)


def part(scene, number, base):
    """A part of the stack as its own pull request: a branch with one small commit, and gh's answers about it."""
    repo, branch = scene.repo, f"feat/retry-part-{number - 20}"
    repo.git("checkout", "-q", "-b", branch, base)
    sha = repo.commit(f"part{number}.py", "x = 1\n")
    repo.git("push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    scene.gh.rule(rf"^pr view {number} ", {
        "number": number, "title": f"Fix retries (part {number - 20} of 2)", "body": "", "state": "OPEN", "url": "",
        "isDraft": number > 21, "author": {"login": "octo"}, "baseRefName": base.removeprefix("origin/"),
        "headRefName": branch, "headRefOid": sha, "labels": [], "isCrossRepository": False}, first=True)
    scene.gh.rule(rf"^api repos/acme/widget/commits/{sha}/statuses", [], first=True)
    scene.gh.rule(rf"^api repos/acme/widget/commits/{sha}/check-runs", {"total_count": 0, "check_runs": []}, first=True)
    return sha


def run_review(scene, capsys, *more):
    code = cli.main(["review", "7", "--repo", str(scene.repo.path), "--json", *more])
    return code, json.loads(capsys.readouterr().out)


def test_a_big_pr_of_ours_is_split_and_its_parts_are_reviewed_instead(scene, fake_jury, fake_jev, monkeypatch, capsys):
    sha = big(scene)
    heads = [part(scene, 21, "origin/staging"), part(scene, 22, "origin/feat/retry-part-1")]
    monkeypatch.setattr(handoff, "split", lambda args, pr: handoff.Split([21, 22]))
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}})
    code, data = run_review(scene, capsys)
    assert (code, data["outcome"], data["split"], data["rounds"]) == (0, "fail", [21, 22], [])
    assert data["reason"] == ("it is over the size limit, so `pr --split` made it a stack of 2 pull requests (#21, #22): "
                              "review and merge those instead")
    assert [(pull["pr"], pull["outcome"], pull["sha"]) for pull in data["parts"]["pulls"]] == [
        (21, "pass", heads[0]), (22, "pass", heads[1])]
    by_sha = {status["sha"]: status for status in scene.statuses()}
    assert by_sha[sha]["state"] == "failure" and "made it a stack of 2 pull requests (#21, #22)" in by_sha[sha]["description"]
    assert [by_sha[head]["state"] for head in heads] == ["success", "success"]
    assert len(fake_jury.calls("ask_peer")) == 2 and len(scene.comments()) == 4, "the big diff itself went to no reviewer"


def test_a_big_pr_that_could_not_be_split_is_reviewed_in_pieces_and_says_why(scene, fake_jury, fake_jev, pr_command, capsys):
    big(scene)
    pr_command(False)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}})
    code, data = run_review(scene, capsys)
    assert (code, data["outcome"], data["pieces"], data["split"]) == (0, "pass", 2, [])
    assert data["notes"] == ["This pull request is over the size limit and was not split (`pr --split` is not in this "
                             "build), so it was reviewed here."]
