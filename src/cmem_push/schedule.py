"""The system's own timer for the hourly review (see hourly.py): a launchd agent on macOS. One per
repo and per user, named after the repo.

    schedule.on(made, repo, slug, dry)   # write the files and load them
    schedule.off(made, slug, dry)        # stop it and remove the files

Both return a State. A file this tool did not write, or one edited since, is never replaced or removed.
A schedule that cannot be loaded is taken away again: there is never a file that looks like one and
does not run. The timer runs the copy of the code that set it up.
"""
import os
import plistlib
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import CmemError, config, hourly, installed, proc

LAUNCHCTL = "CMEM_PUSH_LAUNCHCTL"  # another binary; the tests name a fake
SOURCE = Path(__file__).resolve().parents[1]
EVERY = 3600
TIMEOUT = 60    # seconds for one call to launchctl
NO_JOB = 113    # launchctl print: no such job in the domain
STOPPING = 60   # seconds for a run that is going to stop
# A timer starts with almost no environment, so what this shell had is written down: where the tools are
# and which agent folder holds the sign-ins. Only these names, so no token ends up in the file.
CARRIED = ("PATH", "CMEM_PUSH_GH", "CMEM_PUSH_DEVIN", "CMEM_PUSH_JEV", "CMEM_PUSH_JURY_MODULE", "CMEM_PUSH_JURY_PYTHON",
           "CMEM_PUSH_ROUTER", "CMEM_PUSH_AVAILABILITY", "CMEM_PUSH_ACTOR", *installed.NAMED)
TOKENS = ("GH_TOKEN", "GITHUB_TOKEN")


@dataclass
class State:
    slug: str
    files: dict                                  # path -> text, what is or would be there
    on: bool                                     # whether it runs every hour once this call is over
    changed: list = field(default_factory=list)  # the paths this call wrote or removed, or would
    notes: list = field(default_factory=list)


def system() -> str:
    return sys.platform


def places(slug) -> list[Path]:
    """The files that make up this repo's schedule, whether or not they are there."""
    if system() != "darwin":
        raise CmemError(f"there is no schedule for this system ({system()}): it uses launchd on macOS. Nothing was changed.")
    return [Path.home() / "Library" / "LaunchAgents" / f"{hourly.label(slug)}.plist"]


def _environment() -> dict:
    env = {name: os.environ[name] for name in CARRIED if os.environ.get(name, "").strip()}
    # No python cache: a run must not add a file to the checkout it runs from, or uninstall would keep it.
    env.update(PYTHONPATH=str(SOURCE), PYTHONDONTWRITEBYTECODE="1", CMEM_PUSH_HOME=str(config.home().absolute()),
               CMEM_PUSH_CHANNEL=config.channel())
    for name, value in env.items():
        if any(ord(char) < 32 for char in value):
            raise CmemError(f"{name} holds a line break or another control character, so it cannot be written "
                            "into a schedule", exit_code=2)
    return env


def files(repo, slug) -> dict[Path, str]:
    """Each file of the schedule and its text."""
    if not sys.executable:
        raise CmemError("cannot tell which python is running, so no schedule can be written")
    cmd = [sys.executable, "-P", "-m", "cmem_push.hourly", "--repo", str(repo), "--slug", slug]
    env, log, where = _environment(), str(hourly.log_file(slug).absolute()), places(slug)
    # ExitTimeOut: how long a run told to stop has before it is killed. It needs GRACE for its own commands.
    agent = {"Label": hourly.label(slug), "ProgramArguments": cmd, "EnvironmentVariables": env,
             "StartInterval": EVERY, "RunAtLoad": False, "ExitTimeOut": hourly.GRACE + 15,
             "StandardOutPath": log, "StandardErrorPath": log}
    return {where[0]: plistlib.dumps(agent).decode()}


def _tool(*args) -> proc.Result:
    binary = os.environ.get(LAUNCHCTL, "").strip() or "launchctl"
    result = proc.run([binary, *map(str, args)], timeout=TIMEOUT)
    if result.missing or result.timed_out:
        raise CmemError(f"{binary} cannot be run, so no schedule can be turned on or off: "
                        + (f"no answer in {TIMEOUT} seconds" if result.timed_out else result.err.strip()))
    return result


def _domain() -> str:
    return f"gui/{os.getuid()}"


def loaded(slug) -> bool:
    """Whether launchd has the job. Only its own "no such job" counts as no: anything else it says may
    mean it cannot see a job that is there."""
    result = _tool("print", f"{_domain()}/{hourly.label(slug)}")
    if result.ok or result.code == NO_JOB:
        return result.ok
    raise CmemError(f"cannot tell whether the schedule for {slug} is on, so it was left as it is: {_said(result)}")


def _said(result) -> str:
    return (result.err or result.out).strip() or f"exit {result.code}"


def _load(slug) -> str:
    """Why it could not be loaded, or ""."""
    result = _tool("bootstrap", _domain(), places(slug)[0])
    return "" if result.ok else _said(result)


def _unload(slug) -> None:
    """Stop the timer, and a run that is going. It returns when both are gone."""
    if not loaded(slug):
        return
    result = _tool("bootout", f"{_domain()}/{hourly.label(slug)}")
    end = time.monotonic() + STOPPING
    while loaded(slug):  # launchd answers before the job is gone, and loading it again too early fails
        if not result.ok or time.monotonic() > end:
            raise CmemError(f"the schedule for {slug} could not be stopped, so it was left as it is: {_said(result)}")
        time.sleep(0.5)


def _free(made, where, then) -> None:
    for path in where:
        if (path.is_symlink() or path.exists()) and not made.ours(path):
            raise CmemError(f"{path} was not written by cmem-push, or it was edited since. It was left as it is and "
                            f"{then}. Stop and remove it yourself, then run this again.")


def _remove(made, where) -> None:
    for path in where:
        path.unlink(missing_ok=True)
        made.drop(path)
    made.save()


def _write(made, path, text, slug) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, fresh = tempfile.mkstemp(dir=path.parent, prefix=".cmem-push-")  # mkstemp: only this user may read it
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(text)
    os.replace(fresh, path)
    made.add(path, "schedule", config.channel(), slug, sha256=installed.digest(path))
    made.save()


def on(made, repo, slug, dry) -> State:
    wanted = files(repo, slug)
    state = State(slug, {str(path): text for path, text in wanted.items()}, on=True)
    _free(made, wanted, "nothing was scheduled")
    state.notes += [f"{name} is set in this shell and is not written to the schedule: the hourly run uses the account "
                    "`gh auth login` signed in" for name in TOKENS if os.environ.get(name)]
    there = [path for path in wanted if path.exists()]
    running = bool(there) and loaded(slug)
    same = len(there) == len(wanted) and all(path.read_text(encoding="utf-8") == text for path, text in wanted.items())
    if running and same:
        return state
    state.changed = [str(path) for path in wanted]
    if dry:
        state.on = running
        return state
    hourly.folder().mkdir(parents=True, exist_ok=True)  # the system opens the log there before the run starts
    if there:
        _unload(slug)
    try:
        for path, text in wanted.items():
            _write(made, path, text, slug)
        why = _load(slug)
    except OSError as exc:
        why = str(exc)
    except BaseException:
        _remove_quietly(made, slug, wanted)
        raise
    if why:
        _remove_quietly(made, slug, wanted)
        raise CmemError(f"the schedule for {slug} could not be loaded: {why}. Its files were removed "
                        "again, so it is off.")
    return state


def _remove_quietly(made, slug, where) -> None:
    """After a failure: take the files away whatever the timer tool says, so the first error is the one reported."""
    try:
        _unload(slug)
    except CmemError:
        pass
    try:
        _remove(made, where)
    except CmemError:
        pass


def off(made, slug, dry) -> State:
    where = places(slug)
    there = [path for path in where if path.is_symlink() or path.exists()]
    _free(made, there, f"the schedule for {slug} may still be on")
    state = State(slug, {}, on=dry and bool(there), changed=[str(path) for path in there])
    if not dry:
        if there:
            _unload(slug)
        if there or any(str(path) in made.entries for path in where):
            _remove(made, where)
    return state
