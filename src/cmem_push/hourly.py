"""One unattended run for one repo: finish what can be finished on our own branches, then review every
open pull request.

    python -P -m cmem_push.hourly --repo PATH --slug owner/name

The system starts this every hour once `cmem-push install --schedule` has set it up. It decides
nothing itself: it runs `resolve --pr N --push` and `review --all` as their own processes, so each
keeps its own ledger row, and it ends with the worst of their exit codes.

It must never go round in circles, because nobody is watching it spend:

- One run per repo at a time. The lock is held by the run and by the command it started, so a review
  that outlives its run still keeps the next one out.
- A head is resolved once. What did not work on a commit is not tried on that commit again.
- Without write access it does nothing: a review that may set no status would be repeated every hour.
- The commands run with CMEM_PUSH_SCHEDULED=1, and with the LLM Jury's own Stop hook off. A model that
  finishes a pull request would otherwise set off another review on every answer it gives.
"""
import argparse
import contextlib
import fcntl
import importlib.util
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import CmemError, config, gh, gitio, modes, paths, records, staging

SCHEDULED = "CMEM_PUSH_SCHEDULED"  # "1" in everything a schedule started
QUIET = {SCHEDULED: "1", "LLMJURY_CROSS_REVIEW": "off"}
LEFT_ALONE = ("blocked", "held", "incident")  # what resolve itself leaves until the head moves
RESOLVE_SECONDS = 3600      # after this no further pull request is started on
ONE_RESOLVE_SECONDS = 7200  # one pull request; the model router alone may take an hour
REVIEW_SECONDS = 6 * 3600
GRACE = 30                  # seconds a command gets to stop its own models once it is told to
LOG_BYTES = 5_000_000
now = time.monotonic
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")


def label(slug) -> str:
    """The name of this repo's schedule, lock and log. GitHub ignores case in a repo's name, so this does."""
    if not _SLUG.fullmatch(str(slug)) or ".." in str(slug):
        raise CmemError(f"{slug!r} is not a GitHub owner/name, so it cannot have a schedule", exit_code=2)
    return "cmem-push.review." + str(slug).replace("/", ".").lower()


def folder() -> Path:
    return config.home() / "schedule"


def lock_file(slug) -> Path:
    return folder() / f"{label(slug)}.lock"


def log_file(slug) -> Path:
    return folder() / f"{label(slug)}.log"


def say(line) -> None:
    print(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {line}", flush=True)


class Busy(Exception):
    pass


@contextlib.contextmanager
def lock(slug):
    """Hold the repo's lock. It is the system's lock on the file, so a run that died has let go of it
    whatever the file says; the process id inside is there to name the owner."""
    path = lock_file(slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    held = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        was = os.read(held, 32).decode(errors="replace").strip()
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy(f"the last run (process {was or 'unknown'}) or a command it started is still going") from None
        if was:
            say(f"the last run (process {was}) ended without finishing: its lock was taken over")
        os.ftruncate(held, 0)
        os.pwrite(held, f"{os.getpid()}\n".encode(), 0)
        try:
            yield held
        finally:  # empty means the run ended, well or badly; a process id left in it means it was cut off
            os.ftruncate(held, 0)
    finally:
        os.close(held)


def trim(log: Path, most: int = LOG_BYTES) -> None:
    """Keep the log from growing for ever. The system holds it open to append, so it is emptied in place."""
    if log.is_file() and log.stat().st_size > most:
        shutil.copyfile(log, log.with_name(log.name + ".1"))
        os.truncate(log, 0)


def _hears_ctrl_c() -> None:
    """Runs in the command's process before the command does. A run started in the background (nohup, a
    shell's &) is made to ignore Ctrl-C and its commands would inherit that; one that ignores it could
    never be told to stop, only killed when its grace was over."""
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def start(cmd, cwd, held, limit) -> int | None:
    """Run one command to its end, with its output going where ours goes. None when its time ran out."""
    try:
        child = subprocess.Popen(cmd, cwd=cwd, env={**os.environ, **QUIET}, stdin=subprocess.DEVNULL,
                                 pass_fds=() if held is None else (held,), start_new_session=True,
                                 preexec_fn=_hears_ctrl_c)  # this process starts no threads, so this is safe
    except OSError as exc:
        say(f"could not start {cmd[0]}: {exc}")
        return 3
    try:
        code = child.wait(limit)
        return code if code >= 0 else 3  # ended by a signal: it did not finish
    except BaseException as stop:  # Ctrl-C's signal, so the command stops its own models and records the run
        child.send_signal(signal.SIGINT)
        try:
            child.wait(GRACE)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
        if isinstance(stop, subprocess.TimeoutExpired):
            return None
        raise


def _command(repo, name, *args) -> list[str]:
    return [sys.executable, "-P", "-m", "cmem_push", name, *args, "--repo", str(repo), "--json"]


def _has(name) -> bool:
    return importlib.util.find_spec(f"{__package__}.commands.{name}") is not None


def needs(slug, cfg, pull) -> str:
    """Why this pull request cannot land as it is, or "" when it can, or when its head had its turn."""
    number, head = int(pull["number"]), pull["headRefOid"]
    last = records.last_pr_action(slug, number)
    last = last if last and last["sha"] == head else None
    if last and last["action"] in LEFT_ALONE:
        return ""
    if any(row["pr"] == number and row["sha"] == head for row in records.resolutions(slug)):
        return ""
    if pull.get("mergeable") == "CONFLICTING":
        return "it conflicts with the base"
    if any(found["severity"] == "blocking" for found in records.open_findings(slug, number)):
        return "it has open blocking findings"
    if last and last["action"] == "triaged" and (cfg.triage.verdicts.get(last["verdict"]) or {}).get("next") == "finish":
        return "triage left a list of gaps"
    globs = cfg.paths.generated
    if globs and any(paths.matches(file["path"], globs, "paths.generated")
                     for file in gh.pr_view(slug, number, "files").get("files") or []):
        return "it carries generated files"
    return ""


def resolve(slug, cfg, held) -> int:
    """`resolve --push` on each pull request that needs it and that `resolve --all --own` would take
    (staging.owned). A contributor's branch and a person's draft are left alone. One PR at a time, so
    each gets its own time limit and one turn per head."""
    worst, began = 0, now()
    fields = f"number,headRefOid,mergeable,{staging.OWN_FIELDS}"
    for pull in sorted(gh.pr_list(slug, base=cfg.base, fields=fields), key=lambda found: found["number"]):
        if not staging.owned(pull):
            continue
        number, why = pull["number"], needs(slug, cfg, pull)
        if not why:
            continue
        if now() - began >= RESOLVE_SECONDS:
            say(f"#{number} is left for the next run: an hour went into resolving")
            break
        say(f"resolving #{number}: {why}")
        code = start(_command(cfg.repo, "resolve", "--pr", str(number), "--push"), cfg.repo, held, ONE_RESOLVE_SECONDS)
        if code is None:
            note = f"the scheduled resolve was stopped after {ONE_RESOLVE_SECONDS} seconds: out of time"
            records.add_pr_action(slug, number, pull["headRefOid"], "blocked", note=note)
            say(f"#{number}: {note}")
            code = 3
        say(f"resolve #{number} ended with exit {code}")
        worst = max(worst, code)
    return worst


def run(repo, slug, held) -> int:
    origin = gitio.origin_slug(repo)
    if origin.lower() != slug.lower():
        raise CmemError(f"{repo} now has the origin {origin}, and this schedule is for {slug}: nothing was run", exit_code=2)
    modes.require_full(origin, config.actor(), "the hourly run")
    worst = 0
    if _has("resolve"):
        try:
            worst = resolve(origin, config.load(repo), held)
        except CmemError as exc:  # the review does not depend on it
            say(f"resolving stopped: {exc}")
            worst = exc.exit_code
    else:
        say("this build has no resolve command: going on to the review")
    if not _has("review"):
        raise CmemError("this build has no review command, so nothing was reviewed")
    code = start(_command(repo, "review", "--all"), repo, held, REVIEW_SECONDS)
    if code is None:
        say(f"the review was stopped after {REVIEW_SECONDS} seconds; the next run goes on with what has no status")
    say("review " + ("ran out of time" if code is None else f"ended with exit {code}"))
    return max(worst, 3 if code is None else code)


def _stop(*_):
    raise KeyboardInterrupt


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="cmem_push.hourly", description="one scheduled run for one repo")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--slug", required=True, help="the owner/name this schedule was made for")
    args = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, _stop)  # what launchd and systemd send to stop a job
    try:
        with lock(args.slug) as held:
            trim(log_file(args.slug))
            say(f"hourly run for {args.slug} in {args.repo} (process {os.getpid()})")
            return run(Path(args.repo), args.slug, held)
    except Busy as busy:
        say(f"{busy}: nothing was started")
        return 0
    except CmemError as exc:
        say(f"blocked: {exc}" if exc.exit_code == 3 else f"failed: {exc}")
        return exc.exit_code
    except KeyboardInterrupt:
        say("stopped before it was done")
        return 3


if __name__ == "__main__":
    sys.exit(main())
