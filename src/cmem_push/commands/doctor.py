"""doctor: which tools are present and signed in. git and gh are required; the rest are reported."""
import os
from pathlib import Path

from .. import cli, config, decision, gh, proc

NEEDS_REPO = False
TIMEOUT = 30  # seconds for one tool to answer


def register(subparsers):
    parser = subparsers.add_parser("doctor", help="check that the tools are present and signed in")
    parser.set_defaults(func=run)


def _command(name: str, cmd: list[str]) -> dict:
    result = proc.run(cmd, timeout=TIMEOUT)
    # a tool that failed says why on stderr; one that worked says its version on stdout
    said = ((result.out or result.err) if result.ok else (result.err or result.out)).strip().splitlines()
    return {"name": name, "required": True, "ok": result.ok, "detail": said[0] if said else ""}


def _file(name: str, path, executable: bool = True) -> dict:
    ok = bool(path) and Path(path).is_file() and os.access(path, os.X_OK if executable else os.R_OK)
    return {"name": name, "required": False, "ok": ok, "detail": str(path or "not found")}


def _node() -> dict:
    """stage, promote and triage decide with it; the other commands run without it."""
    found = {**_command("node", [decision.node(), "--version"]), "required": False}
    if found["ok"] and not decision.usable(found["detail"]):
        found.update(ok=False, detail=f"{found['detail']} is too old: stage, promote and triage need {decision.NEEDS}")
    return found


def run(args) -> int:
    checks = [_command("git", ["git", "--version"]),
              _command("gh", [gh.binary(), "--version"]),
              _command("gh auth", [gh.binary(), "auth", "status"]),
              _node(),
              _file("devin", config.devin_bin()),
              _file("jev", config.jev_launcher()),
              _file("jury module", config.jury_module(), executable=False),
              _file("jury python", config.jury_python())]
    checks += [{"name": f"command {name}", "required": True, "ok": False, "detail": why}
               for name, why in sorted(cli.BROKEN.items())]
    ok = all(check["ok"] for check in checks if check["required"])
    lines = [f"{'ok' if c['ok'] else 'MISSING' if c['required'] else 'missing':<9}{c['name']:<13}{c['detail']}"
             for c in checks]
    cli.emit(args, {"ok": ok, "repo": args.slug, "checks": checks}, "\n".join(lines))
    return 0 if ok else 3
