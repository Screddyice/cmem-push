"""Fixtures for the CLI tests: a throwaway command, and a command file that cannot be imported."""
import sys

import pytest

from cmem_push import commands

HELLO = '''
from cmem_push import CmemError, cli

NEEDS_REPO = {needs_repo}


def register(subparsers):
    parser = subparsers.add_parser("hello", help="say hello")
    parser.add_argument("--code", type=int, default=0)
    parser.add_argument("--boom", default="")
    parser.add_argument("--quiet", action="store_true")
    parser.set_defaults(func=run)


def run(args):
    if args.boom == "known":
        raise CmemError("bad setting", exit_code=2)
    if args.boom == "stop":
        raise KeyboardInterrupt
    if args.boom == "late":
        cli.emit(args, {{"where": args.repo}}, "half done")
        raise CmemError("failed after the answer was printed")
    if args.boom == "returns-false":
        return False
    if args.boom == "returns-text":
        return "done"
    if args.boom == "exit":
        raise SystemExit(args.code)
    if args.boom == "claims-ok":
        cli.emit(args, {{"ok": True, "found": 3}})
        return args.code
    if args.boom:
        raise RuntimeError("kaboom")
    if args.quiet:
        return args.code
    args.detail["greeting"] = "hi"
    cli.emit(args, {{"repo": str(args.repo), "slug": args.slug, "branch": args.branch,
                    "base": args.config.base if args.config else None}}, "hello there")
    return args.code
'''


@pytest.fixture
def hello(tmp_path, monkeypatch):
    """Drop a new command file beside the real ones; nothing else is registered by hand."""
    def install(needs_repo=True):
        extra = tmp_path / "extra_commands"
        extra.mkdir(exist_ok=True)
        (extra / "hello.py").write_text(HELLO.format(needs_repo=needs_repo))
        (extra / "helper.py").write_text("VALUE = 1\n")
        monkeypatch.setattr(commands, "__path__", [*commands.__path__, str(extra)])
        for name in ("hello", "helper"):
            monkeypatch.delitem(sys.modules, f"cmem_push.commands.{name}", raising=False)
    return install


@pytest.fixture
def broken_command(tmp_path, monkeypatch):
    extra = tmp_path / "broken_commands"
    extra.mkdir()
    (extra / "broken.py").write_text("import a_module_that_is_not_installed\n")
    monkeypatch.setattr(commands, "__path__", [*commands.__path__, str(extra)])
    monkeypatch.delitem(sys.modules, "cmem_push.commands.broken", raising=False)
