"""Entry point: finds the commands, runs one and records the run in the ledger.

A command is a module in cmem_push.commands that defines register(subparsers). It calls
subparsers.add_parser(name, help=...), which already carries --repo and --json, and
parser.set_defaults(func=run). run(args) returns the exit code or raises CmemError, and prints its
result with emit(args, data, text). Before run, cli sets args.repo (the root as a Path),
args.slug ("owner/name" or None), args.branch (None when detached), args.sha, args.config and
args.detail, a dict saved with the ledger row. A module with NEEDS_REPO = False also runs outside
a git repo; args.repo and args.config are then None.
"""
import argparse
import importlib
import json
import pkgutil
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from . import CmemError, commands, config, gitio, ledger


def emit(args, data: dict, text: str = "") -> None:
    """With --json: data as one JSON object on stdout, text on stderr. Otherwise text on stdout."""
    args.emitted = True
    if args.json:
        print(json.dumps(data, default=str))
    if text:
        print(text, file=sys.stderr if args.json else sys.stdout)


class _Subparsers:
    """Hands every command a parser that already has the shared flags."""

    def __init__(self, real):
        self.real = real

    def add_parser(self, name, **kwargs):
        parser = self.real.add_parser(name, **kwargs)
        parser.add_argument("--repo", default=".", help="repository path (default: current directory)")
        parser.add_argument("--json", action="store_true", help="one JSON object on stdout, text on stderr")
        return parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cmem-push", description=sys.modules[__package__].__doc__)
    subparsers = _Subparsers(parser.add_subparsers(dest="command", metavar="command", required=True))
    for info in sorted(pkgutil.iter_modules(commands.__path__), key=lambda found: found.name):
        try:
            module = importlib.import_module(f"{commands.__name__}.{info.name}")
        except Exception as exc:  # one command file that cannot load must not pass for a missing command
            raise CmemError(f"cannot load the command file {info.name}.py: {type(exc).__name__}: {exc}") from exc
        if hasattr(module, "register"):
            module.register(subparsers)
    return parser


def _run(args, target: Path) -> int:
    config.channel()  # a channel that does not exist would leave this run out of every ledger
    try:
        args.repo = gitio.root(target)
    except gitio.GitError:  # a mistyped --repo is a usage error even for a command that needs no repo
        if getattr(sys.modules[args.func.__module__], "NEEDS_REPO", True) or not target.is_dir():
            raise
    if args.repo:
        args.branch = gitio.branch(args.repo)
        args.sha = gitio.run(args.repo, "rev-parse", "--verify", "-q", "HEAD").out.strip()
        args.slug = gitio.parse_slug(gitio.run(args.repo, "config", "--get", "remote.origin.url").out)
        args.config = config.load(args.repo)
    return int(args.func(args) or 0)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        args = build_parser().parse_args(argv)
    except (SystemExit, CmemError) as stop:  # a usage error, or a command file that cannot be loaded
        usage = isinstance(stop, SystemExit)
        code = (stop.code if isinstance(stop.code, int) else 2) if usage else stop.exit_code
        error = "usage error" if usage else str(stop)
        if not usage:
            print(f"cmem-push: {error}", file=sys.stderr)
        if code and "--json" in argv:
            print(json.dumps({"command": None, "ok": False, "exit_code": code, "error": error}))
        return code
    target = Path(args.repo).expanduser().resolve()
    args.repo = args.slug = args.branch = args.sha = args.config = None
    args.detail, args.emitted, error = {}, False, ""
    started, clock = datetime.now(timezone.utc).isoformat(timespec="seconds"), time.monotonic()
    try:
        code = _run(args, target)
    except CmemError as exc:
        code, error = exc.exit_code, str(exc)
    except KeyboardInterrupt:  # stopped by hand: still one ledger row, as a run that did not finish
        code, error = 3, "interrupted"
    except Exception as exc:  # a crash is a check that could not run: blocked, never a pass
        code, error = 3, f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    if error:
        args.detail["error"] = error
        print(f"cmem-push {args.command}: {error}", file=sys.stderr)
        if args.json and not args.emitted:
            print(json.dumps({"command": args.command, "ok": False, "exit_code": code, "error": error}))
    try:  # the contract has three outcomes: a usage or config error (2) is recorded as failed, like 1
        ledger.record_run(args.command, args.slug or str(args.repo or target), args.branch or "",
                          args.sha or "", started, int((time.monotonic() - clock) * 1000),
                          {0: "ok", 3: "blocked"}.get(code, "failed"), args.detail)
    except Exception as exc:  # the ledger must never hide the command's own result
        print(f"cmem-push: ledger: could not record this run: {exc}", file=sys.stderr)
    return code
