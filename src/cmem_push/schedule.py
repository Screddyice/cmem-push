"""The system's own timer for the hourly review (see hourly.py): a launchd agent on macOS, a systemd user
timer on Linux. One per repo and per user, named after the repo.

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

from . import CmemError, config, hourly, installed, lessons, proc
from .secrets import has_secret

LAUNCHCTL, SYSTEMCTL = "CMEM_PUSH_LAUNCHCTL", "CMEM_PUSH_SYSTEMCTL"  # another binary; the tests name a fake
SOURCE = Path(__file__).resolve().parents[1]
EVERY = 3600
TIMEOUT = 60    # seconds for one call to launchctl or systemctl
NO_JOB = (113,)       # launchctl print: no such job in the domain
NOT_ACTIVE = (3, 4)   # systemctl is-active: not active, no such unit
NOT_LOADED = 5        # systemctl stop: no such unit is loaded, so nothing of it runs
STOPPING = 60   # seconds for a run that is going to stop
# A timer starts with almost no environment, so what this shell had is written down: where the tools are
# and which agent folder holds the sign-ins. Only these names, so no token ends up in the file. The private
# words go along with a lessons source: without them the run would hand on lessons this shell leaves out.
CARRIED = ("PATH", "CMEM_PUSH_GH", "CMEM_PUSH_DEVIN", "CMEM_PUSH_JEV", "CMEM_PUSH_JURY_MODULE", "CMEM_PUSH_JURY_PYTHON",
           "CMEM_PUSH_ROUTER", "CMEM_PUSH_AVAILABILITY", "CMEM_PUSH_ACTOR", lessons.CORPUS, lessons.MEM,
           lessons.PRIVATE, *installed.NAMED)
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


def _mac() -> bool:
    if system() != "darwin" and not system().startswith("linux"):
        raise CmemError(f"there is no schedule for this system ({system()}): it uses launchd on macOS and a systemd "
                        "user timer on Linux. Nothing was changed.")
    return system() == "darwin"


def places(slug) -> list[Path]:
    """The files that make up this repo's schedule, whether or not they are there."""
    name = hourly.label(slug)
    if _mac():
        return [Path.home() / "Library" / "LaunchAgents" / f"{name}.plist"]
    return [Path.home() / ".config" / "systemd" / "user" / f"{name}.{kind}" for kind in ("service", "timer")]


def _environment() -> dict:
    env = {name: os.environ[name] for name in CARRIED if os.environ.get(name, "").strip()}
    sources = [name for name in (lessons.CORPUS, lessons.MEM) if name in env]
    for name in sources:
        if has_secret(env[name]):
            raise CmemError(f"{name} holds a secret, and a schedule never does: let the command read it itself",
                            exit_code=2)
    if not sources:
        env.pop(lessons.PRIVATE, None)  # nothing to leave out, so the words stay out of the file
    # No python cache: a run must not add a file to the checkout it runs from, or uninstall would keep it.
    env.update(PYTHONPATH=str(SOURCE), PYTHONDONTWRITEBYTECODE="1", CMEM_PUSH_HOME=str(config.home().absolute()),
               CMEM_PUSH_CHANNEL=config.channel())
    for name, value in env.items():
        if any(ord(char) < 32 for char in value):
            raise CmemError(f"{name} holds a line break or another control character, so it cannot be written "
                            "into a schedule", exit_code=2)
    return env


def _quoted(word, dollar="$") -> str:
    """One word for a systemd unit file: quoted, with its specifiers and variables taken literally."""
    word = word.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", dollar)
    return f'"{word}"'


def files(repo, slug, shown=False) -> dict[Path, str]:
    """Each file of the schedule and its text. shown: as it may be printed, without the private words."""
    if not sys.executable:
        raise CmemError("cannot tell which python is running, so no schedule can be written")
    cmd = [sys.executable, "-P", "-m", "cmem_push.hourly", "--repo", str(repo), "--slug", slug]
    env, log, where = _environment(), str(hourly.log_file(slug).absolute()), places(slug)
    if shown and lessons.PRIVATE in env:
        env[lessons.PRIVATE] = "(set, not shown)"
    if _mac():
        # ExitTimeOut: how long a run told to stop has before it is killed. It needs GRACE for its own commands.
        agent = {"Label": hourly.label(slug), "ProgramArguments": cmd, "EnvironmentVariables": env,
                 "StartInterval": EVERY, "RunAtLoad": False, "ExitTimeOut": hourly.GRACE + 15,
                 "StandardOutPath": log, "StandardErrorPath": log}
        return {where[0]: plistlib.dumps(agent).decode()}
    made_by = "# Written by `cmem-push install --schedule`. Turn it off with `cmem-push install --unschedule`.\n"
    service = [f"[Unit]\nDescription=cmem-push review of {slug}\n\n[Service]\nType=oneshot",
               "ExecStart=" + " ".join(_quoted(word, "$$") for word in cmd),
               *(f"Environment={_quoted(f'{name}={value}')}" for name, value in env.items()),
               *(f"Standard{stream}=append:{log.replace('%', '%%')}" for stream in ("Output", "Error")),
               # mixed: only the run is told to stop, and it stops its own commands. 1: a pull request did
               # not pass, which is an answer and not a broken service.
               "KillMode=mixed", "SuccessExitStatus=1"]
    timer = (f"[Unit]\nDescription=cmem-push review of {slug}, hourly\n\n[Timer]\nOnCalendar=hourly\n"
             "RandomizedDelaySec=10min\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n")
    return {where[0]: made_by + "\n".join(service) + "\n", where[1]: made_by + timer}


def _tool(*args) -> proc.Result:
    named = os.environ.get(LAUNCHCTL if _mac() else SYSTEMCTL, "").strip()
    binary = named or ("launchctl" if _mac() else "systemctl")
    result = proc.run([binary, *([] if _mac() else ["--user"]), *map(str, args)], timeout=TIMEOUT)
    if result.missing or result.timed_out:
        raise CmemError(f"{binary} cannot be run, so no schedule can be turned on or off: "
                        + (f"no answer in {TIMEOUT} seconds" if result.timed_out else result.err.strip()))
    return result


def _domain() -> str:
    return f"gui/{os.getuid()}"


def loaded(slug) -> bool:
    """Whether the timer is there. Only the tool's own "no such job" or "not active" counts as no:
    anything else it says may mean it cannot see a timer that is there."""
    name = hourly.label(slug)
    result = _tool("print", f"{_domain()}/{name}") if _mac() else _tool("is-active", "--quiet", f"{name}.timer")
    if result.ok or result.code in (NO_JOB if _mac() else NOT_ACTIVE):
        return result.ok
    raise CmemError(f"cannot tell whether the schedule for {slug} is on, so it was left as it is: {_said(result)}")


def _said(result) -> str:
    return (result.err or result.out).strip() or f"exit {result.code}"


def _load(slug) -> str:
    """Why it could not be loaded, or ""."""
    if _mac():
        steps = [("bootstrap", _domain(), places(slug)[0])]
    else:
        steps = [("daemon-reload",), ("enable", "--now", places(slug)[1].name)]
    for step in steps:
        result = _tool(*step)
        if not result.ok:
            return _said(result)
    return ""


def _unload(slug) -> None:
    """Stop the timer, and a run that is going. It returns when both are gone."""
    name = hourly.label(slug)
    if loaded(slug):
        result = _tool("bootout", f"{_domain()}/{name}") if _mac() else _tool("disable", "--now", f"{name}.timer")
        end = time.monotonic() + STOPPING
        while loaded(slug):  # launchd answers before the job is gone, and loading it again too early fails
            if not result.ok or time.monotonic() > end:
                raise CmemError(f"the schedule for {slug} could not be stopped, so it was left as it is: {_said(result)}")
            time.sleep(0.5)
    if _mac():
        return  # bootout stopped the run too
    # Also with the timer off already: an earlier call may have turned it off and not stopped the run.
    stopped = _tool("stop", f"{name}.service")
    if not stopped.ok and stopped.code != NOT_LOADED:
        raise CmemError(f"the timer for {slug} is off, but its run could not be stopped and may still be going, so "
                        f"the files were left: {_said(stopped)}")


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
    if not _mac():
        _tool("daemon-reload")


def _write(made, path, text, slug) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, fresh = tempfile.mkstemp(dir=path.parent, prefix=".cmem-push-")  # mkstemp: only this user may read it
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(text)
    os.replace(fresh, path)
    made.add(path, "schedule", config.channel(), slug, sha256=installed.digest(path))
    made.save()


def _lessons_note() -> list:
    env = _environment()
    if not (lessons.CORPUS in env or lessons.MEM in env):
        return []
    now = "keeps the private words set now" if lessons.PRIVATE in env else "holds no private words, because none are set"
    return [f"the schedule {now} ({lessons.PRIVATE}). The hourly run does not see a later change: after one, run "
            "--schedule again, or it can hand a reviewer a lesson you meant to leave out"]


def on(made, repo, slug, dry) -> State:
    wanted = files(repo, slug)
    state = State(slug, {str(path): text for path, text in files(repo, slug, shown=True).items()}, on=True)
    state.notes += _lessons_note()
    _free(made, wanted, "nothing was scheduled")
    state.notes += [f"{name} is set in this shell and is not written to the schedule: the hourly run uses the account "
                    "`gh auth login` signed in" for name in TOKENS if os.environ.get(name)]
    if not _mac():
        state.notes.append("a user timer stops when you log out, unless `loginctl enable-linger` was run once")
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
