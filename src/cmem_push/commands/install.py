"""install: keep one channel of this tool on the machine, in CMEM_PUSH_HOME/channels/<channel>.

A channel is a git checkout that follows one branch of the tool's own repo: `base` for staging and
`production` for production, as that repo's .cmem-push.json names them. It only ever moves by a
fast-forward, so work someone left in it is never lost. Every skill in the checkout is then linked
into each agent config folder on the machine, and a `cmem-push` launcher is written to a folder on
the PATH. A file or link install did not make stays as it is. --uninstall takes away what install
made for the channel and nothing else; the ledger stays.

--schedule and --unschedule are separate from all that: they turn the hourly review of one repo on and
off for this user (see schedule.py and hourly.py). A plain install never does.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .. import CmemError, assets, cli, config, gitio, hourly, installed, ledger, modes, schedule, steps

NEEDS_REPO = False  # it installs the tool itself; only --schedule and --unschedule use --repo
CHANNELS = tuple(name for name in config.CHANNELS if name != "dev")  # dev is a checkout you run in place
PACKAGE = Path("src") / "cmem_push"
DONE = {"clone": "cloned", "update": "updated", "migrate": "migrated", "link": "linked", "unlink": "removed",
        "write": "wrote", "remove": "removed"}


def register(subparsers):
    parser = subparsers.add_parser("install", help="install or update one channel of cmem-push for this user")
    parser.add_argument("--channel", choices=CHANNELS, help="default: production")
    parser.add_argument("--dry-run", action="store_true", help="say what would change and change nothing")
    other = parser.add_mutually_exclusive_group()
    other.add_argument("--uninstall", action="store_true",
                       help="remove what install made for the channel; the ledger is kept")
    other.add_argument("--schedule", action="store_true",
                       help="review the open pull requests of --repo every hour on this machine")
    other.add_argument("--unschedule", action="store_true", help="turn the hourly review of --repo off")
    parser.add_argument("--source", default="", help="git URL or path to install from (default: where this "
                                                     "channel or this code came from)")
    parser.set_defaults(func=run)


class Plan:
    """What the run did, or with --dry-run what it would do. Nothing in a dry run touches the disk."""

    def __init__(self, dry: bool):
        self.dry, self.actions, self.lines = dry, [], []

    def add(self, action: str, said: str, **more) -> None:
        self.note(action, **more)
        self.say(action, said)

    def note(self, action: str, **more) -> None:
        self.actions.append({"action": action, **more})

    def say(self, action: str, said: str) -> None:
        self.lines.append(f"would {action} {said}" if self.dry else f"{DONE[action]} {said}")


def _source(given: str, made: installed.Made, checkout: Path) -> str:
    """--source, else what the checkout already follows, else the origin of the checkout this code runs from."""
    if given.startswith("-"):
        raise CmemError(f"refusing the source {given!r}: git would read it as an option", exit_code=2)
    if given and Path(given).expanduser().exists():  # a path is kept in full, so it means the same from any folder
        given = str(Path(given).expanduser().resolve())
    if checkout.is_symlink() or checkout.exists():
        if not made.ours(_ours(checkout)):
            raise CmemError(f"nothing shows that {checkout} is still the checkout install cloned there, so it was "
                            "left as it is. Nothing was changed: move it away and run install again.")
        follows = gitio.origin_url(checkout)
        if given and given != follows:
            raise CmemError(f"{checkout} follows {follows}, not {given}: uninstall the channel first to "
                            "install it from somewhere else", exit_code=2)
        return follows
    if given:
        return given
    try:
        tool = assets.checkout()
    except CmemError as exc:
        raise CmemError(f"{exc}, so there is nothing to install from: pass --source", exit_code=exc.exit_code) from None
    return gitio.origin_url(tool) or str(tool)


def _ours(checkout: Path) -> Path:
    """The folder, once it is known to be a git checkout of its own. Whether install made it is for Made.ours."""
    try:
        if checkout.is_dir() and gitio.root(checkout).resolve() == checkout.resolve():
            return checkout
    except gitio.GitError as exc:
        if exc.exit_code != 2:
            raise
    raise CmemError(f"{checkout} is there but is not a checkout this tool can update. Nothing was changed: "
                    "move it away and run install again.")


def _not_the_tool(checkout: Path, where: str, then: str = "") -> CmemError:
    origin = gitio.run(checkout, "config", "--get", "remote.origin.url").out.strip()
    return CmemError(f"{origin or checkout} is not a cmem-push checkout: {where} has no {PACKAGE}/__main__.py{then}",
                     exit_code=2)


def _branch(checkout: Path, channel: str, where: str = "it") -> str:
    """The branch the channel follows, read from the checkout as it stands. The checkout has to hold the tool."""
    if not (checkout / PACKAGE / "__main__.py").is_file():
        raise _not_the_tool(checkout, where)
    settings = config.load(checkout)
    return settings.base if channel == "staging" else settings.production


def _clone(made: installed.Made, source: str, checkout: Path, channel: str) -> str:
    checkout.parent.mkdir(parents=True, exist_ok=True)
    gitio.git(checkout.parent, "clone", "-q", "--", source, checkout.name)
    try:  # the folder is this run's own until it is a working channel, so a failed install leaves nothing behind
        branch = _branch(checkout, channel)
        gitio.git(checkout, "switch", "-q", branch)
        _branch(checkout, channel, f"its {branch} branch")  # the default branch held the tool; this one must too
        made.add_clone(checkout, channel)
        made.save()
    except BaseException:
        shutil.rmtree(checkout, ignore_errors=True)
        raise
    return branch


def _remote_sha(checkout: Path, branch: str) -> str:
    """Where the branch is at the source right now, read without fetching."""
    found = gitio.git(checkout, "ls-remote", "origin", f"refs/heads/{branch}").split()
    if not found:
        raise CmemError(f"the source of {checkout} has no {branch} branch")
    return found[0]


def _update(checkout: Path, branch: str) -> None:
    gitio.fetch(checkout)
    if not gitio.has_path(checkout, f"origin/{branch}", f"{PACKAGE.as_posix()}/__main__.py"):
        left = gitio.head_sha(checkout)[:8]  # moving there would leave a launcher that runs nothing
        raise _not_the_tool(checkout, f"its {branch} branch now", f". The checkout was left at {left}.")
    try:
        if gitio.branch(checkout) != branch:
            gitio.git(checkout, "switch", "-q", branch)
        gitio.git(checkout, "merge", "-q", "--ff-only", f"origin/{branch}")
    except gitio.GitError as exc:
        raise CmemError(f"cannot fast-forward {checkout} to origin/{branch}: it holds commits or edits of its "
                        f"own. Nothing was overwritten. ({exc})") from None


def _link(plan: Plan, made: installed.Made, link: Path, target: Path, channel: str) -> str | None:
    """Point link at target. Returns why it was left alone, or None when it is (or would be) ours and right."""
    launcher = "the cmem-push launcher goes there, not the skill"  # CMEM_PUSH_BIN can name a skills folder
    if installed.real(link) == installed.real(installed.launcher()):
        return launcher
    if link.is_symlink() or link.exists():
        if not made.ours(link):
            made.drop(link)
            return "it was not made by cmem-push"
        if not link.is_symlink():  # a launcher from a run with another CMEM_PUSH_BIN: ours, but not a link
            return launcher
        if os.readlink(link) == str(target):
            return None
    if not plan.dry:
        try:
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink():
                link.unlink()
            link.symlink_to(target)
        except OSError as exc:
            return f"it could not be made ({exc.strerror})"
        made.add(link, "link", channel, target)
    plan.note("link", path=str(link), target=str(target))
    return None


def _link_skills(plan: Plan, made: installed.Made, checkout: Path, channel: str) -> dict:
    """A link per skill in every agent folder found now, and in every folder install linked into before."""
    folders, notes = installed.agent_dirs()
    places, kept, wanted = [folder / "skills" for folder in folders], [], {}
    # A folder can have two names (a link to another agent's folder). A link keeps the name it was recorded under.
    recorded = {installed.real(old): old for old in made.links() if made.ours(old)}
    seen = {place.resolve() for place in places}
    for old in made.links():  # a folder found through a variable last time is kept up to date without it
        if old.parent.is_dir() and old.parent.resolve() not in seen:
            seen.add(old.parent.resolve())
            places.append(old.parent)
    known = checkout.exists()
    names = sorted(found.parent.name for found in (checkout / "skills").glob("*/SKILL.md"))
    for place in places:
        if not known:  # a dry run before the first clone: the skills are not known by name yet
            plan.add("link", f"every skill of the channel into {place}", path=str(place / "*"),
                     target=str(checkout / "skills" / "*"))
            continue
        before = len(plan.actions)
        for name in names:
            spot = installed.real(place / name)
            link = wanted[spot] = recorded.get(spot, place / name)
            why = _link(plan, made, link, checkout / "skills" / name, channel)
            if why:
                kept.append({"path": str(link), "why": why})
        count = len(plan.actions) - before
        if count:
            plan.say("link", f"{count} skill{'s' * (count != 1)} into {place}")
    for old in made.links() if known else []:
        spot = installed.real(old)
        if wanted.get(spot) == old:
            continue
        if spot not in wanted and made.ours(old):  # the skill left the channel, so its link would point at nothing
            if not plan.dry:
                old.unlink()
            plan.add("unlink", f"{old}: the channel no longer has that skill", path=str(old))
        if not plan.dry:
            made.drop(old)
    if not plan.dry:
        made.save()
    return {"agents": [str(folder) for folder in folders], "kept": kept, "notes": notes}


def _launcher_is_free(made: installed.Made) -> None:
    path = installed.launcher()
    if (path.is_symlink() or path.exists()) and not made.ours(path):
        raise CmemError(f"{path} is already there and install did not write it, or it was edited since. It was "
                        f"left as it is and nothing was installed. Move it away, or set {installed.BIN} to "
                        "another folder, then run install again.")


def _write_launcher(plan: Plan, made: installed.Made, checkout: Path, channel: str) -> list[str]:
    path, text = installed.launcher(), installed.launcher_text(checkout, channel)
    notes = [] if installed.on_path(path.parent) else [
        f"{path.parent} is not on your PATH: add it to run cmem-push by name"]
    if path.is_file() and path.read_text(encoding="utf-8", errors="replace") == text:
        return notes
    if not plan.dry:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, fresh = tempfile.mkstemp(dir=path.parent, prefix=".cmem-push-")  # a new name, so nothing is replaced
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        os.chmod(fresh, 0o755)
        os.replace(fresh, path)  # the path was free or ours: _launcher_is_free checked before anything changed
        made.add(path, "launcher", channel, checkout, sha256=installed.digest(path))
        made.save()
    plan.add("write", f"{path}, which runs the {channel} channel", path=str(path))
    return notes


def _holds_work(checkout: Path) -> bool:
    """True when removing the checkout would lose something: edits, new files, a stash or commits not at its source."""
    return bool(gitio.git(checkout, "status", "--porcelain") or gitio.git(checkout, "stash", "list")
                or gitio.git(checkout, "rev-list", "--count", "HEAD", "--branches", "--not", "--remotes") != "0")


def _remove_checkout(checkout: Path) -> None:
    """Remove the channel's checkout. When this very code runs from it (the installed launcher), that
    waits until the command has ended: the run is recorded with the migrations in that folder, so
    removing it first would lose the row."""
    def late():
        try:
            shutil.rmtree(checkout)
        except OSError as exc:
            print(f"cmem-push install: could not remove {checkout}: {exc}", file=sys.stderr)
    if assets.ROOT.resolve() == checkout.resolve():
        atexit.register(late)
    else:
        shutil.rmtree(checkout)


def _uninstall(args, plan: Plan, made: installed.Made, checkout: Path, channel: str) -> int:
    kept, code = [], 0
    for slug in sorted({made.entries[str(path)]["target"] for path in made.of(channel, "schedule")}):
        for path in schedule.off(made, slug, plan.dry).changed:  # first: it would go on running a checkout that is gone
            plan.add("remove", f"{path}: the hourly review of {slug} is off", path=path)
    for path in made.of(channel, "launcher") + made.of(channel, "link"):
        if not (path.is_symlink() or path.exists()):
            made.drop(path)  # someone already removed it
        elif not made.ours(path):
            kept.append({"path": str(path), "why": "it was changed after install"})
            made.drop(path)
        else:
            action = "unlink" if made.entries[str(path)]["kind"] == "link" else "remove"
            if not plan.dry:
                path.unlink()
                made.drop(path)
            plan.add(action, str(path), path=str(path))
    if checkout.is_symlink() or checkout.exists():
        try:
            git_checkout = bool(_ours(checkout))
        except gitio.GitError:
            raise
        except CmemError:  # its .git folder is gone: the launcher and links above are removed all the same
            git_checkout = False
        if made.entries.get(str(checkout), {}).get("kind") != "checkout":
            kept.append({"path": str(checkout), "why": "install did not clone it"})
        elif not git_checkout:
            kept.append({"path": str(checkout), "why": "it is no longer a git checkout (its .git folder is gone), so "
                         "nothing shows whether it holds work: look through it and remove it yourself"})
            code = 3
        elif not made.ours(checkout):
            kept.append({"path": str(checkout), "why": "nothing shows that it is still the checkout install cloned "
                         "there: look through it, and if you do not need it remove it yourself"})
        elif _holds_work(checkout):
            kept.append({"path": str(checkout), "why": "it holds work that is not at its source"})
            code = 1
        else:
            if not plan.dry:
                _remove_checkout(checkout)
                made.drop(checkout)
            plan.add("remove", str(checkout), path=str(checkout))
    else:
        made.drop(checkout)
    if not plan.dry:
        made.save()
    args.detail.update(channel=channel, uninstall=True, dry_run=plan.dry, kept=len(kept))
    lines = plan.lines or [f"nothing of the {channel} channel is installed"]
    lines += [f"kept {item['path']}: {item['why']}" for item in kept]
    lines.append(f"the {channel} ledger was kept: {config.home() / channel / 'ledger.db'}")
    cli.emit(args, {"ok": code == 0, "channel": channel, "dry_run": plan.dry, "uninstall": True,
                    "checkout": str(checkout), "actions": plan.actions, "kept": kept, "notes": []}, "\n".join(lines))
    return code


def _schedule(args, plan: Plan, made: installed.Made) -> int:
    """--schedule and --unschedule, for the repo --repo names."""
    if args.channel or args.source:
        raise CmemError("--schedule and --unschedule take --repo only: the schedule runs the copy of cmem-push it is "
                        "set up with", exit_code=2)
    if not args.slug:
        known = sorted({e["target"] for e in made.entries.values() if e.get("kind") == "schedule"})
        raise CmemError("run this in a repo with a GitHub origin, or name one with --repo"
                        + (f". There are schedules for: {', '.join(known)}" if known else ""), exit_code=2)
    slug, log = args.slug, str(hourly.log_file(args.slug))
    with steps.step(args, "schedule"):
        if args.schedule:
            schedule.places(slug)  # a system without a timer is said before anything is asked of GitHub
            modes.require_full(slug, config.actor(), "an hourly review")  # without it every run would end blocked
            state = schedule.on(made, args.repo, slug, plan.dry)
        else:
            state = schedule.off(made, slug, plan.dry)
    for path in state.changed:
        plan.add("write" if args.schedule else "remove", path, path=path)
    if args.schedule:
        now = ("already on" if not state.changed else "not on yet" if not state.on
               else "on, with other settings" if plan.dry else "on, and the first run is within the hour")
        lines = [*plan.lines, f"the hourly review of {slug} is {now}"]
        lines += [f"\n{path}:\n{text}" for path, text in state.files.items()] if plan.dry else []
        lines += [f"it runs the {config.channel()} channel from {schedule.SOURCE}", f"log: {log}", *state.notes]
    else:
        lines = [*plan.lines, f"the hourly review of {slug} is " + ("still on" if state.on else "off")]
    args.detail.update(channel=config.channel(), schedule="on" if args.schedule else "off", dry_run=plan.dry)
    cli.emit(args, {"dry_run": plan.dry, "actions": plan.actions, "notes": state.notes, "schedule": {
        "on": state.on, "repo": slug, "label": hourly.label(slug), "files": state.files, "log": log}}, "\n".join(lines))
    return 0


def run(args) -> int:
    channel, plan = args.channel or "production", Plan(args.dry_run)
    made = installed.Made()  # read first: without the list of what install made, nothing may be changed
    if args.schedule or args.unschedule:
        return _schedule(args, plan, made)
    checkout = config.home() / "channels" / channel
    database = config.home() / channel / "ledger.db"
    if args.uninstall:
        return _uninstall(args, plan, made, checkout, channel)
    _launcher_is_free(made)
    source = _source(args.source, made, checkout)
    was = sha = branch = None
    with steps.step(args, "checkout"):
        if not checkout.exists():
            if not plan.dry:
                branch = _clone(made, source, checkout, channel)
                sha = gitio.head_sha(checkout)
            plan.add("clone", f"{source} into {checkout}" + (f" at {sha[:8]} on {branch}" if sha else ""))
        else:
            branch, was = _branch(checkout, channel), gitio.head_sha(checkout)
            sha = _remote_sha(checkout, branch)
            if gitio.run(checkout, "merge-base", "--is-ancestor", sha, "HEAD").ok:
                sha = was  # the checkout already holds everything the source has
            if sha != was and not plan.dry:
                _update(checkout, branch)
                branch, sha = _branch(checkout, channel), gitio.head_sha(checkout)
            if sha != was:
                plan.add("update", f"{checkout} from {was[:8]} to {sha[:8]} on {branch}")
    with steps.step(args, "ledger"):
        if plan.dry:
            if not database.exists():
                plan.add("migrate", f"the {channel} ledger at {database}", applied=[])
        else:
            applied = ledger.migrate(database, checkout / PACKAGE / "migrations")
            if applied:
                plan.add("migrate", f"the {channel} ledger at {database} ({', '.join(applied)})", applied=applied)
    with steps.step(args, "skills"):
        linked = _link_skills(plan, made, checkout, channel)
    with steps.step(args, "launcher"):
        linked["notes"] += _write_launcher(plan, made, checkout, channel)
    args.detail.update(channel=channel, sha=sha, dry_run=plan.dry, kept=len(linked["kept"]))
    lines = plan.lines or [f"{channel} is up to date at {sha[:8]} in {checkout}"]
    lines += [f"kept {kept['path']}: {kept['why']}" for kept in linked["kept"]] + linked["notes"]
    cli.emit(args, {"channel": channel, "dry_run": plan.dry, "checkout": str(checkout), "source": source,
                    "branch": branch, "was": was, "sha": sha, "launcher": str(installed.launcher()),
                    "actions": plan.actions, **linked}, "\n".join(lines))
    return 0
