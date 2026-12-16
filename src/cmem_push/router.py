"""The model router: hand one task to the best model that can take it, and learn which model served.

    result = router.run("claude", brief, worktree, read_only=True)
    if not result.ok:
        raise CmemError(result.reason)      # every model failed: blocked, exit 3

The router is the binary named by CMEM_PUSH_ROUTER, else `route-model` on the PATH, else
~/.local/bin/route-model. It picks the model, moves to the next one when a provider is out of
credits, and prints one JSON object that says what happened. This module runs it once and reads
that object. No router, a router that ran out of time, or an answer in an unknown shape raises
RouterError (exit 3). Nothing here picks a model or retries.
"""
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import CmemError, proc
from .jev import has_secret

NAME = "route-model"
RUN_SECONDS = 3600  # the router gives each model its own limit; this covers a slow model and a fallback
_OPTIONAL = {"served_models": list, "model": str, "via": str, "reply": str}  # null or left out: not given
_HOST = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
QUIET = {"LLMJURY_CROSS_REVIEW": "off"}  # set for the router and every model it starts


class RouterError(CmemError):
    """The router could not be run or its answer could not be read. Blocked (exit 3)."""

    def __init__(self, message: str):
        super().__init__(message, exit_code=3)


@dataclass(frozen=True)
class RouterResult:
    ok: bool                 # a model served the task
    model: str | None        # the model that served, as the provider named it; None when none did
    output: str              # the start of the model's reply, or of the last error (the router cuts it short)
    attempts: list = field(default_factory=list)  # one {"via", "model", "ok", "kind", "seconds", ...} per model tried
    reason: str = ""         # why it is not ok; empty when it is
    via: str | None = None   # the provider CLI of the last model tried


def binary() -> str:
    """The router to run. Raises RouterError when there is none."""
    named = os.environ.get("CMEM_PUSH_ROUTER", "").strip()
    if named:
        found = shutil.which(os.path.expanduser(named))
        if not found:
            raise RouterError(f"the model router was not found or cannot be run: {named} (CMEM_PUSH_ROUTER)")
        return os.path.abspath(found)  # the router is started in another folder, where a relative path is lost
    fallback = Path.home() / ".local" / "bin" / NAME
    found = shutil.which(NAME) or shutil.which(str(fallback))
    if not found:
        raise RouterError(f"no model router: {NAME} is not on the PATH or at {fallback}; set CMEM_PUSH_ROUTER")
    return found


def run(host: str, task: str, cwd, read_only: bool = False, escalate: bool = False,
        timeout: float = RUN_SECONDS) -> RouterResult:
    """Give task to the router for host, to be done in the folder cwd.

    read_only asks for a model run that edits nothing. escalate starts one step up the router's
    ladder, for a second try after a failed one. ok is False when every model failed; the caller
    decides what that means (for `resolve` it is exit 3). A timeout stops the router and every
    model it started, and can leave half-made edits in cwd.
    """
    if not isinstance(host, str) or not _HOST.match(host):
        raise ValueError(f"not a router host: {host!r}")
    if not isinstance(task, str) or not task.strip():
        raise ValueError("the task for the router is empty")
    if has_secret(task):
        raise RouterError("the task for the router matches a secret pattern; nothing was sent")
    if not Path(cwd).is_dir():
        raise RouterError(f"no such folder for the router to work in: {cwd}")
    # The task goes in on stdin: the router reads it there when --task is left out. One argument has
    # a size limit (128 KB on Linux) that a brief with conflicted hunks can pass, and it shows in `ps`.
    cmd = [binary(), "run", "--host", host, "--cwd", str(cwd)]
    cmd += ["--read-only"] if read_only else []
    cmd += ["--escalate"] if escalate else []
    # With the LLM Jury's own Stop hook on, every answer from a model the router starts sets off a review.
    done = proc.run(cmd, cwd=str(cwd), input=task, timeout=timeout, env=QUIET)
    if done.timed_out:
        raise RouterError(f"the model router did not finish in {timeout}s")
    if done.missing or done.code == 126:
        raise RouterError(f"the model router could not start: {_last_line(done.err)}")
    return _result(done)


def _result(done: proc.Result) -> RouterResult:
    entry = _entry(done.out)
    if entry is None:
        said = _last_line(done.err) or _last_line(done.out) or "it printed nothing"
        raise RouterError(f"the model router gave no result (exit {done.code}): {said}")
    ok, attempts = entry.get("ok"), entry.get("attempts")
    if (not isinstance(ok, bool) or not isinstance(attempts, list) or not all(isinstance(a, dict) for a in attempts)
            or any(entry.get(name) is not None and not isinstance(entry[name], kind)
                   for name, kind in _OPTIONAL.items())):
        raise RouterError(f"the model router's result has an unknown shape: {json.dumps(entry)[:300]}")
    if ok != (done.code == 0):  # the router exits 0 only when a model served; anything else is a broken router
        raise RouterError(f"the model router's exit code ({done.code}) does not agree with its result "
                          f"(ok is {str(ok).lower()})")
    served = [name for name in entry.get("served_models") or [] if isinstance(name, str) and name]
    routed, via, output = entry.get("model"), entry.get("via"), entry.get("reply") or ""
    if ok:
        return RouterResult(True, ", ".join(served) or routed, output, attempts, "", via)
    tried = "; ".join(f"{a.get('via')}:{a.get('model')} ({a.get('kind') or 'failed'})" for a in attempts)
    return RouterResult(False, None, output, attempts, "every model failed" + (f": {tried}" if tried else ""), via)


def _entry(out: str) -> dict | None:
    """The JSON object on the last line the router printed, or None."""
    lines = [line for line in out.splitlines() if line.strip()]
    try:
        entry = json.loads(lines[-1]) if lines else None
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def _last_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""
