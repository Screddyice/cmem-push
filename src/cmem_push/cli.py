"""Entry point: finds the commands, runs one and records the run in the ledger.

A command is a module in cmem_push.commands that defines register(subparsers). It calls
subparsers.add_parser(name, help=...), which already carries --repo and --json, and
parser.set_defaults(func=run). run(args) returns the exit code or raises CmemError, and prints its
result with emit(args, data, text). Before run, cli sets args.repo (the root as a Path),
args.slug ("owner/name" or None), args.branch (None when detached), args.sha, args.config and
args.detail, a dict saved with the ledger row. cli starts that dict with "scheduled": whether a
schedule started the run (CMEM_PUSH_SCHEDULED=1, or GITHUB_EVENT_NAME=schedule); no command sets it
itself. It is a fact for bench, never a permission: promote decides who may promote on its own.
A module with NEEDS_REPO = False also runs outside a git repo; args.repo and args.config are then None.
"""
import argparse
import importlib
import json
import os
import pkgutil
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from . import CmemError, commands, config, gitio, ledger


BROKEN: dict[str, str] = {}  # command files that could not be imported in this process: name -> why


def emit(args, data: dict, text: str = "") -> None:
    """Give the command's answer. With --json, data is the one JSON object main prints when the command
    ends, with "ok" and "exit_code" set from how it ended (ok is false whenever the exit code is not 0),
    and text goes to stderr. Otherwise text goes to stdout."""
    args.emitted, args.answer = True, data
    if text:
        print(text, file=sys.stderr if args.json else sys.stdout)


class _Subparsers:
    """Hands every command a parser that already has the shared flags."""

    def __init__(self, real):
        self.real, self.names = real, {}

    def add_parser(self, name, **kwargs):
        parser = self.names[name] = self.real.add_parser(name, **kwargs)
        parser.add_argument("--repo", default=".", help="repository path (default: current directory)")
        parser.add_argument("--json", action="store_true", help="one JSON object on stdout, text on stderr")
        return parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cmem-push", description=sys.modules[__package__].__doc__)
    subparsers = _Subparsers(parser.add_subparsers(dest="command", metavar="command", required=True))
    BROKEN.clear()
    for info in sorted(pkgutil.iter_modules(commands.__path__), key=lambda found: found.name):
        before = set(subparsers.names)
        try:
            module = importlib.import_module(f"{commands.__name__}.{info.name}")
            if hasattr(module, "register"):  # a file without register is a helper, not a command
                module.register(subparsers)
        except (Exception, SystemExit) as exc:  # a file that exits while loading is broken too; Ctrl-C still stops
            # Failing to import and failing to register are the same thing to the caller. The command
            # stays in the list and is blocked when asked for, so it can never pass for an unknown or
            # missing command. The others still run, and doctor reports the broken file.
            why = f"cannot load the command file {info.name}.py: {type(exc).__name__}: {exc}".rstrip(": ")
            for name in (set(subparsers.names) - before) or {info.name}:  # what it had registered so far
                if name not in subparsers.names:
                    subparsers.add_parser(name, help="cannot be loaded: run doctor")
                subparsers.names[name].set_defaults(func=None)
                BROKEN[name] = why
    parser.command_names = set(subparsers.names)
    return parser


def scheduled() -> bool:
    """Whether a schedule started this run, for the ledger: the hourly run sets CMEM_PUSH_SCHEDULED=1, and
    GitHub sets GITHUB_EVENT_NAME=schedule on a scheduled workflow."""
    return os.environ.get("CMEM_PUSH_SCHEDULED") == "1" or os.environ.get("GITHUB_EVENT_NAME") == "schedule"


def _record(command, where, branch, sha, started, clock, code, detail) -> None:
    """One ledger row. The contract has three outcomes: a usage or config error (2) is failed, like 1."""
    try:
        ledger.record_run(command, where, branch, sha, started, int((time.monotonic() - clock) * 1000),
                          {0: "ok", 3: "blocked"}.get(code, "failed"), detail)
    except Exception as exc:  # the ledger must never hide the command's own result
        print(f"cmem-push: ledger: could not record this run: {exc}", file=sys.stderr)


def _run(args, target: Path) -> int:
    if args.command in BROKEN:
        raise CmemError(BROKEN[args.command])
    config.channel()  # a channel that does not exist would leave this run out of every ledger
    try:
        args.repo = gitio.root(target)
    except gitio.GitError:  # a mistyped --repo is a usage error even for a command that needs no repo
        if getattr(sys.modules[args.func.__module__], "NEEDS_REPO", True) or not target.is_dir():
            raise
    if args.repo:
        args.branch = gitio.branch(args.repo)
        head = gitio.run(args.repo, "rev-parse", "--verify", "-q", "HEAD")
        args.sha = gitio._answer(head, "the commit HEAD names")  # "" when there is no commit yet
        args.slug = gitio.parse_slug(gitio.origin_url(args.repo))
        args.config = config.load(args.repo)
    code = args.func(args)
    if code is None:
        return 0
    if isinstance(code, bool) or not isinstance(code, int):  # False would otherwise pass for exit 0
        raise CmemError(f"the {args.command} command returned {code!r}, not an exit code")
    return code


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    started, clock = datetime.now(timezone.utc).isoformat(timespec="seconds"), time.monotonic()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:  # argparse has printed the usage error, or the help that was asked for
        code = stop.code if isinstance(stop.code, int) else 2
        if code:
            # Named when the command was, and never with what was typed after it.
            named = argv[0] if argv and argv[0] in parser.command_names else None
            if "--json" in argv:
                print(json.dumps({"command": named, "ok": False, "exit_code": code, "error": "usage error"}))
            _record(named or "(usage)", "", "", "", started, clock, code,
                    {"scheduled": scheduled(), "error": "usage error"})
        return code
    target = Path(args.repo).expanduser().resolve()
    args.repo = args.slug = args.branch = args.sha = args.config = None
    args.detail, args.emitted, args.answer, error = {"scheduled": scheduled()}, False, None, ""
    for name, why in BROKEN.items():
        if name != args.command:
            print(f"cmem-push: warning: {why}", file=sys.stderr)
    try:
        code = _run(args, target)
    except CmemError as exc:
        code, error = exc.exit_code, str(exc)
    except KeyboardInterrupt:  # stopped by hand: still one ledger row, as a run that did not finish
        code, error = 3, "interrupted"
    except SystemExit as stop:  # a command that calls exit still gets its ledger row and its one answer
        code = stop.code if isinstance(stop.code, int) else (0 if stop.code is None else 1)
        error = f"the command called exit({stop.code!r})" if code else ""
    except Exception as exc:  # a crash is a check that could not run: blocked, never a pass
        code, error = 3, f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    if error:
        args.detail["error"] = error
        print(f"cmem-push {args.command}: {error}", file=sys.stderr)
    if args.json:  # exactly one object, printed last, never a success beside a failure
        answer = {"command": args.command}
        if args.emitted:  # the command's own answer; ok and exit_code are stamped on so the two cannot disagree
            answer = dict(args.answer) if isinstance(args.answer, dict) else {"answer": args.answer}
        answer["ok"] = bool(answer.get("ok", True)) and code == 0
        answer["exit_code"] = code
        if error:
            answer = {"command": args.command, "ok": False, "exit_code": code, "error": error}
            if args.emitted:
                answer["partial"] = args.answer
        print(json.dumps(answer, default=str))
    _record(args.command, args.slug or str(args.repo or target), args.branch or "", args.sha or "",
            started, clock, code, args.detail)
    return code
