"""pr: check a change, prove it, and open or update its pull request.

    cmem-push pr             gates, then lint, typecheck, test and e2e in a clean work tree of the commit,
                             then the red-first proof, then the push and the pull request
    cmem-push pr --check     the diff gates alone, and the cmem-push/size status (what CI runs)

The change is everything from where the branch left its base (the merge base with origin/<base>) to
the commit. The base is --base, else the base of the branch's open pull request, else the repo's.
Nothing is pushed or opened unless every check passed, and nothing at all in advisory mode.
"""
import functools
import time
from dataclasses import dataclass

from .. import CmemError, baseline, cli, config, gates, gh, gitio, modes, opening, proof, steps

SIZE_STATUS = "cmem-push/size"


def register(subparsers) -> None:
    parser = subparsers.add_parser("pr", help="check a change and open or update its pull request")
    parser.add_argument("--base", default="", help="the branch the pull request goes into (default: the open "
                        "pull request's base, else the repo's base)")
    parser.add_argument("--check", action="store_true", help="run the diff gates only and set the "
                        f"{SIZE_STATUS} status; runs no test and opens nothing")
    parser.add_argument("--head", default="", help="with --check: the commit to check instead of HEAD "
                        "(in CI, the pull request's head commit)")
    parser.add_argument("--draft", action="store_true", help="open the pull request as a draft")
    parser.add_argument("--no-tests-reason", default="", metavar="WHY", help="why this change needs no test; "
                        "it waives the red-first proof and goes into the pull request")
    parser.add_argument("--title", default="", help="the title (default: the oldest commit's subject)")
    parser.add_argument("--what", default="", help="what changes (default: the commit subjects)")
    parser.add_argument("--why", default="", help="why (default: the oldest commit's message body)")
    parser.set_defaults(func=run)


@dataclass
class Target:
    """What one run is about."""
    base: str  # the branch the pull request goes into
    start: str  # the merge base: where the change starts
    head: str  # the commit being checked
    branch: str | None  # None in CI, where the commit is checked out without its branch
    pr: dict | None  # the open pull request from this branch, when there is one
    author: str  # the login the change belongs to


def _usage(message: str) -> CmemError:
    return CmemError(message, exit_code=2)


def resolve(args) -> Target:
    """Work out the base, the commit and the pull request, or stop with a usage error (exit 2)."""
    repo, cfg, word = args.repo, args.config, "check" if args.check else "open"
    if not args.slug:
        raise _usage("this repo's origin is not on GitHub, so it has no pull requests")
    if args.head and not args.check:
        raise _usage("--head only goes with --check: without it, the commit is the branch you are on")
    if args.head and not gitio.ref_exists(repo, args.head):
        raise _usage(f"--head {args.head}: no such commit here")
    if not args.sha:
        raise _usage(f"nothing to {word}: this repo has no commit yet")
    head = gitio.head_sha(repo, args.head) if args.head else args.sha
    branch = None if args.head else args.branch
    if not args.check and not branch:
        raise _usage("HEAD is not on a branch. `pr` opens a pull request from a branch: check one out first.")
    found = opening.find(args.slug, branch, args.base or None) if branch else None
    base = args.base or (found or {}).get("baseRefName") or cfg.base
    if not args.check and branch in (base, cfg.production):
        raise _usage(f"you are on {branch}, which pull requests go into. Make a branch for the change first.")
    if not args.check:  # CI checks out what it needs; a person's copy of the base may be days old
        fetched = gitio.run(repo, "fetch", "-q", "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}")
        if not fetched.ok and gitio.ref_exists(repo, f"origin/{base}"):
            raise gitio.GitError(f"could not fetch {base} from origin: {fetched.err.strip()}")
    if not gitio.ref_exists(repo, f"origin/{base}"):
        raise _usage(f"origin/{base} is not known here. Fetch it (git fetch origin {base}), or name the base with --base.")
    start = gitio.merge_base(repo, f"origin/{base}", head)
    if start == head:
        raise _usage(f"nothing to {word}: {head[:12]} is already in origin/{base}")
    author = ((found or {}).get("author") or {}).get("login") or config.actor()
    return Target(base, start, head, branch, found, author)


def _gate_lines(report) -> list[str]:
    lines = []
    for name, failures in report.gates.items():
        lines.append(f"{name}: {'FAILED' if failures else 'passed'}")
        lines += [f"  - {failure}" for failure in failures]
    lines += [f"warning: {warning}" for warning in report.warnings]
    return lines + [f"change: {report.sections['size']}"]


def _answer(args, target: Target, mode: str, report, **more) -> dict:
    return {"command": "pr", "mode": mode, "base": target.base, "merge_base": target.start, "head": target.head,
            "branch": target.branch, "pr": (target.pr or {}).get("number"), "gates": report.to_dict(), **more,
            "steps": args.detail.get("steps", [])}


def _check(args, target: Target, mode: str, report) -> int:
    """--check: the gates were run; say how they went and set the size status. Exit 1 when any gate failed."""
    status = {"context": SIZE_STATUS, "state": "failure" if report.gates["size"] else "success",
              "description": report.sections["size"], "set": mode == modes.FULL}
    if status["set"]:
        with steps.step(args, "status"):
            gh.set_status(args.slug, target.head, SIZE_STATUS, status["state"], status["description"])
        said = f"{SIZE_STATUS}: {status['state']} (set on {target.head[:12]})"
    else:
        said = (f"advisory mode: {target.author} cannot write to {args.slug}, so nothing was set. A run with write "
                f"permission would set {SIZE_STATUS}: {status['state']}")
    where = f"{target.branch or 'commit'} {target.head[:12]} against {target.base}"
    cli.emit(args, _answer(args, target, mode, report, check=True, status=status),
             "\n".join([f"pr --check: {where}", *_gate_lines(report), said]))
    return 0 if report.passed else 1


def _end(args, target: Target, mode: str, report, code: int, said: list, **more) -> int:
    """Give the answer of a full run: the gates, each step's time, what happened last, and the total."""
    seconds = round(time.monotonic() - args.clock, 1)
    lines = [f"pr: {target.branch} {target.head[:12]} into {target.base}", *_gate_lines(report), steps.render(args),
             *said, f"total: {seconds:.1f}s"]
    more = {"ran": [], "proof": None, "baseline": None, "pull_request": None, **more}
    cli.emit(args, _answer(args, target, mode, report, seconds=seconds, **more), "\n".join(filter(None, lines)))
    return code


def _prove(args, target: Target, change) -> tuple[int, list, dict]:
    """Run the commands on the commit and the changed tests on the base code. Returns (exit code, what to
    say, the results); the code is 0 only when everything that is set ran and passed."""
    cfg, repo, judge = args.config, args.repo, None
    early = proof.before(cfg, change.names, args.no_tests_reason)
    if early and not early.ok:  # no test at all, or no way to run one: said before the suite is run
        return (3 if early.status == "blocked" else 1), [f"red-first proof: {early.why}"], {"proof": early}
    known = functools.cache(lambda: baseline.on_base(args, cfg, args.slug, repo, target.start))
    with proof.worktree(repo, target.head) as tree:
        if cfg.commands.baseline and cfg.commands.test:
            judge = baseline.Judge(cfg.commands.failures, known, baseline.rerunner(args, cfg, tree))
        ran = proof.run_all(args, cfg, tree, judges={"test": judge} if judge else None)
    found = {"ran": ran, "baseline": judge.to_dict() if judge else None, "proof": early}
    stopped = next((one for one in ran if one.outcome in ("failed", "blocked")), None)
    if stopped:
        return (3 if stopped.outcome == "blocked" else 1), [f"{stopped.name} did not pass: {stopped.why}",
                                                            stopped.tail()], found
    found["proof"] = proof.red_first(args, cfg, repo, target.start, target.head, change.names, args.no_tests_reason,
                                     known if judge else None)
    said = [f"red-first proof: {found['proof'].why}"]
    return (0 if found["proof"].ok else 3 if found["proof"].status == "blocked" else 1), said, found


def run(args) -> int:
    args.clock = time.monotonic()
    target = resolve(args)
    mode = modes.mode(args.slug, config.actor())
    change = gates.read(args.config, args.repo, target.start, target.head)
    report = gates.run(args.config, change, author=target.author, each=lambda name: steps.step(args, f"gate:{name}"))
    if args.check:
        return _check(args, target, mode, report)
    if gitio.is_dirty(args.repo):
        report.warnings.append("this folder has changes that are not committed. They are not part of this pull "
                               "request and were not tested.")
    if not report.passed:
        return _end(args, target, mode, report, 1, ["The diff gates failed, so nothing was run, pushed or opened."])
    code, said, found = _prove(args, target, change)
    shown = {**found, "ran": [one.to_dict() for one in found.get("ran", [])],
             "proof": found["proof"].to_dict() if found.get("proof") else None}
    if code:
        return _end(args, target, mode, report, code, [*said, "Nothing was pushed or opened."], **shown)
    log = opening.commits(args.repo, target.start, target.head)
    title = opening.title(log, args.title)
    text = opening.block(opening.what(log, args.what), opening.why(log, args.why), found["ran"], found["proof"],
                         report, found["baseline"])
    if mode != modes.FULL:
        would = (f"advisory mode: {config.actor()} cannot write to {args.slug}, so nothing was pushed or opened. A run "
                 f"with write permission would push {target.branch} and "
                 + (f"update pull request #{target.pr['number']}" if target.pr else
                    f"open a pull request into {target.base}: {title}"))
        return _end(args, target, mode, report, 0, [*said, would], **shown)
    with steps.step(args, "open"):
        done = opening.publish(args.repo, args.slug, target.branch, target.head, target.base, title, text,
                               draft=args.draft, retitle=bool(args.title))
    args.detail["pull_request"] = done
    said.append(f"{'opened' if done['created'] else 'updated'} {done['url']}" + (" (draft)" if done["draft"] else ""))
    return _end(args, target, mode, report, 0, said, **{**shown, "pull_request": done})
