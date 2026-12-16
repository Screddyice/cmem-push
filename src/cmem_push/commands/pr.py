"""pr: check a change, prove it, and open or update its pull request.

    cmem-push pr             gates, then lint, typecheck, test and e2e in a clean work tree of the commit,
                             then the red-first proof, then the push and the pull request
    cmem-push pr --check     the diff gates alone, and the cmem-push/size status (what CI runs)

The change is everything from where the branch left its base (the merge base with origin/<base>) to
the commit. The base is --base, else the base of the branch's open pull request, else the repo's.
Nothing is pushed or opened unless every check passed, and nothing at all in advisory mode.

A change over the size limit is not turned back: it is split into a stack of pull requests
(<branch>-part-1, -part-2, ...), each proven on its own, unless --no-split is given.
"""
import functools
import time
from dataclasses import dataclass

from .. import CmemError, baseline, cli, config, gates, gh, gitio, landed, modes, opening, proof, splitting, steps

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
    split = parser.add_mutually_exclusive_group()
    split.add_argument("--split", action="store_true", help="split a change over the size limit into a stack of "
                       "pull requests (the default)")
    split.add_argument("--no-split", action="store_true", help="fail a change over the size limit instead")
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
        # With no copy here, ask origin whether it has the branch: an origin that cannot be asked raises.
        if not fetched.ok and (gitio.ref_exists(repo, f"origin/{base}")
                               or gitio.git(repo, "ls-remote", "origin", f"refs/heads/{base}")):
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

    def judges(tree):  # the baseline's judge for a test run in that folder, when the baseline is on
        if cfg.commands.baseline and cfg.commands.test:
            return {"test": baseline.Judge(cfg.commands.failures, known, baseline.rerunner(args, cfg, tree))}

    with proof.worktree(repo, target.head) as tree:
        judge = (judges(tree) or {}).get("test")
        ran = proof.run_all(args, cfg, tree, judges={"test": judge} if judge else None)
    found = {"ran": ran, "baseline": judge.to_dict() if judge else None, "proof": early, "judges": judges}
    stopped = next((one for one in ran if one.outcome in ("failed", "blocked")), None)
    if stopped:
        return (3 if stopped.outcome == "blocked" else 1), [f"{stopped.name} did not pass: {stopped.why}",
                                                            stopped.tail()], found
    found["proof"] = proof.red_first(args, cfg, repo, target.start, target.head, change.names, args.no_tests_reason,
                                     known if judge else None)
    said = [f"red-first proof: {found['proof'].why}"]
    return (0 if found["proof"].ok else 3 if found["proof"].status == "blocked" else 1), said, found


def _stack(args, target: Target, mode: str, change, found: dict, title: str, wording: tuple,
           done: list) -> tuple | None:
    """Split a change over the limit: plan it, prove each part, and (in full mode) push and open the
    stack. done is the parts that landed already: the stack goes on after them, and its first part goes
    into the base. Returns (what to say, the answer's "split"), or None when it could not be split at all."""
    cfg, repo, (what, why) = args.config, args.repo, wording
    with steps.step(args, "split"):
        plan = splitting.plan(cfg, repo, change, needs_tests=not args.no_tests_reason)
    parts = splitting.build(args, cfg, repo, change, plan, target.branch, title, found["ran"], found["judges"],
                            base=f"origin/{target.base}", landed=len(done))
    if len(parts) < 2 and not done:
        return None
    said, shown, warned, total = [], [], [], parts[-1].number
    before = f" In {target.base} already: {', '.join('#%s' % part['pull_request'] for part in done)}." if done else ""
    for part, base in zip(parts, [target.base, *(part.branch for part in parts)]):
        first = part is parts[0]
        entry = {"number": part.number, "branch": part.branch, "base": base, "commit": part.commit, "files": part.files,
                 "bytes": part.bytes, "count": part.count, "over": part.over, "pull_request": None}
        shown.append(entry)
        report = gates.run(cfg, gates.read(cfg, repo, part.parent, part.commit), author=target.author)
        entry["gates"] = {name: failures for name, failures in report.gates.items() if failures}
        warned += [f"part {part.number} fails a diff gate of its own, so `pr --check` fails on it: {failure}"
                   for failure in report.blocking]
        if mode != modes.FULL:
            continue
        listed = "\n".join(f"- {name}" for name in part.files)
        text = opening.block(
            f"Part {part.number} of {total} of `{target.branch}`, which was over the size limit and was split.{before}\n\n"
            f"{what}\n\nFiles in this part:\n\n{listed}"
            + ("\n\nThis part is over the size limit on its own, so review will take it in pieces." if part.over else ""),
            why, part.ran, found["proof"] if part.number == total else None, report)
        with steps.step(args, "open"):
            entry["pull_request"] = opening.publish(repo, args.slug, part.branch, part.commit, base,
                                                    f"{title} (part {part.number} of {total})", text,
                                                    draft=args.draft or not first,
                                                    ready=first and bool(done) and not args.draft)
        said.append(f"part {part.number} of {total}: {entry['pull_request']['url']} ({part.branch} into {base}"
                    f"{opening.changed(entry['pull_request'], base)})")
    if mode != modes.FULL:
        said.append(f"advisory mode: {config.actor()} cannot write to {args.slug}, so nothing was pushed or opened. A run "
                    f"with write permission would push {' and '.join(part.branch for part in parts)} and open them as "
                    f"a stack into {target.base}")
    elif target.pr and any(entry["pull_request"]["created"] for entry in shown):
        # The pull request that was too big is told where its change went: when a part is first opened, not every run.
        gh.pr_comment(args.slug, target.pr["number"], "This pull request is over the size limit, so `cmem-push pr` "
                      "split it into a stack. Review and merge the parts instead:\n\n" + "\n".join(f"- {line}" for line in said))
    args.detail["split"] = [{"branch": entry["branch"], "pull_request": entry["pull_request"]} for entry in shown]
    said += [f"warning: {warning}" for warning in warned] + [f"note: {note}" for note in plan.notes]
    return said, {"parts": shown, "notes": plan.notes, "warnings": warned, "asked": plan.asked, "landed": done}


def run(args) -> int:
    args.clock = time.monotonic()
    target = resolve(args)
    mode = modes.mode(args.slug, config.actor())
    change = gates.read(args.config, args.repo, target.start, target.head)
    args.detail["diff_bytes"] = change.size.bytes
    report = gates.run(args.config, change, author=target.author, each=lambda name: steps.step(args, f"gate:{name}"))
    if args.check:
        return _check(args, target, mode, report)
    if gitio.is_dirty(args.repo):
        report.warnings.append("this folder has changes that are not committed. They are not part of this pull "
                               "request and were not tested.")
    too_big = bool(report.gates["size"]) and len(report.blocking) == len(report.gates["size"])  # size, nothing else
    if not report.passed and (args.no_split or not too_big):
        why = "The change is over the size limit and --no-split was given" if too_big else "The diff gates failed"
        return _end(args, target, mode, report, 1, [f"{why}, so nothing was run, pushed or opened."])
    log = opening.commits(args.repo, target.start, target.head)
    opening.no_secret(log, args.title)
    there = splitting.on_origin(args.repo, target.branch)
    done = landed.parts(args.slug, target.branch, target.base) if there or too_big else []
    landed.require(args.repo, target.branch, target.base, target.head, done)
    there = splitting.on_origin(args.repo, target.branch, len(done))
    stacked = not args.no_split and (too_big or bool(done and there))  # parts are waiting on the ones that landed
    if stacked:
        splitting.check_parts(args.repo, target.branch, f"origin/{target.base}", target.head, there)
    code, said, found = _prove(args, target, change)
    shown = {"ran": [one.to_dict() for one in found.get("ran", [])], "baseline": found.get("baseline"),
             "proof": found["proof"].to_dict() if found.get("proof") else None, "split": None}
    if code:
        return _end(args, target, mode, report, code, [*said, "Nothing was pushed or opened."], **shown)
    title, wording = opening.title(log, args.title), (opening.what(log, args.what), opening.why(log, args.why))
    stack = _stack(args, target, mode, change, found, title, wording, done) if stacked else None
    now = {part["branch"] for part in stack[1]["parts"]} if stack else set()
    report.warnings += [f"origin still has {name} from an earlier split of {target.branch}, and this run did not use it: "
                        "close its pull request." for name in sorted(there) if name not in now]
    if stack:
        return _end(args, target, mode, report, 0, said + stack[0], **{**shown, "split": stack[1]})
    if too_big:
        report.warnings.append(f"the change is over the size limit ({report.sections['size'].rstrip('.')}) and could "
                               "not be split into parts that pass on their own, so it is one pull request. Review will "
                               "take it in pieces, and `pr --check` sets cmem-push/size to failure on it.")
    text = opening.block(*wording, found["ran"], found["proof"], report, found["baseline"])
    if mode != modes.FULL:
        would = (f"advisory mode: {config.actor()} cannot write to {args.slug}, so nothing was pushed or opened. A run "
                 f"with write permission would push {target.branch} and "
                 + (f"update pull request #{target.pr['number']}"
                    + (f" and move it from {target.pr['baseRefName']} to {target.base}"
                       if target.pr["baseRefName"] != target.base else "") if target.pr else
                    f"open a pull request into {target.base}: {title}"))
        return _end(args, target, mode, report, 0, [*said, would], **shown)
    with steps.step(args, "open"):
        done = opening.publish(args.repo, args.slug, target.branch, target.head, target.base, title, text,
                               draft=args.draft, retitle=bool(args.title))
    args.detail["pull_request"] = done
    said.append(f"{'opened' if done['created'] else 'updated'} {done['url']}" + opening.changed(done, target.base)
                + (" (draft)" if done["draft"] else ""))
    if args.draft and not done["draft"]:
        said.append("--draft changed nothing: the pull request was already open and ready for review, and stays so")
    return _end(args, target, mode, report, 0, said, **{**shown, "pull_request": done})
