"""The app-migration rehearsal, for repos whose migrations are code that runs when the app opens its
database. old and new are clean checkouts of production and of the candidate. Every command runs in one
of them with CMEM_PUSH_DB set to a scratch file in the work folder, so no real database is opened here.

A is production's database, B is a copy of A opened with the candidate's code (the upgrade), and C is a
database the candidate's code made fresh. B must match C, keep A's rows and pass sqlite's own checks.
Then the downgrade guard opens a copy of B with production's code, and the version check asks for a
higher version number whenever the schema changed."""
import re
from pathlib import Path, PurePosixPath

from .. import CmemError, proc, secrets
from . import Outcome, dbfile, sqlite

SETUP_TIMEOUT, OPEN_TIMEOUT, SEED_TIMEOUT = 1800, 600, 600  # seconds; a command that hangs could not run
HINT = 'Set "database.rehearse.seed" or "database.snapshot".'


def _said(result) -> str:
    """The last lines a command printed, for the report. Output that looks like a secret is not repeated."""
    text = " ".join((result.err.strip() or result.out.strip()).splitlines()[-3:])[-400:]
    return "its output was withheld: it matches a secret pattern" if secrets.has_secret(text) else text or "no output"


def _run(command, checkout, db, timeout, what) -> proc.Result:
    """One configured command, in a checkout, pointed at a scratch database. A timeout could not run."""
    result = proc.run(command, cwd=checkout, env={"CMEM_PUSH_DB": str(db)}, timeout=timeout)
    if result.timed_out:
        raise CmemError(f"{what} timed out after {timeout} seconds")
    return result


def _must(command, checkout, db, timeout, what) -> None:
    result = _run(command, checkout, db, timeout, what)
    if not result.ok:
        raise CmemError(f"{what} (exit {result.code}): {_said(result)}")


def _made(path: Path, what: str) -> Path:
    if not path.exists():
        raise CmemError(f'{what} exited 0 but left no database at $CMEM_PUSH_DB. Check "database.rehearse.open".')
    return path


def _guard(out: Outcome, opens: str, old, b: Path, work: Path) -> None:
    """An older build may meet a newer database. It has to refuse it, or open it and keep every row."""
    d = dbfile.copy(b, work / "downgraded.db")
    kept, hashes = dbfile.row_counts(d), dbfile.content_hashes(d)
    result = _run(opens, old, d, OPEN_TIMEOUT, "production's code opening the upgraded database")
    if not result.ok:
        out.data.append(f"Production's code refuses to open the upgraded database (exit {result.code}), so an "
                        "older build cannot damage it.")
        return
    after, now = dbfile.row_counts(d), dbfile.content_hashes(d)
    lost = [f"table {table} had {sqlite._rows(had)} and {f'has {after[table]}' if table in after else 'is gone'} after"
            for table, had in kept.items() if after.get(table, 0) < had]
    if lost:
        out.blocking.append(f"production's code opens the upgraded database and loses rows: {'; '.join(lost)}. An "
                            "older build would damage a newer database.")
        out.data_ok = False
        return
    changed = [table for table in kept if table in now and now[table] != hashes[table]]
    out.warnings += [f"production's code opens the upgraded database and changes the content of table {table}, "
                     "though no rows are lost" for table in changed]
    if not changed:
        out.data.append("Production's code opens the upgraded database and every table keeps its rows.")


def _number(checkout, version, required: bool) -> int | None:
    """The version number in one checkout. The candidate must have one; production may not have one yet."""
    name, path = version["file"], PurePosixPath(version["file"])
    if path.is_absolute() or ".." in path.parts:
        raise CmemError('"database.version.file" must stay inside the repo', exit_code=2)
    file, found = Path(checkout) / path, None
    if file.is_file():
        found = re.search(version["pattern"], file.read_text(encoding="utf-8", errors="replace"), re.M)
    elif required:
        raise CmemError(f"{name} is not in the candidate's checkout, so the schema version could not be read")
    if found is None:
        if required:
            raise CmemError(f'"database.version.pattern" does not match anything in the candidate\'s {name}, so the '
                            "schema version could not be read")
        return None
    try:
        return int(found[1])
    except (ValueError, TypeError, IndexError):
        raise CmemError('"database.version.pattern" must have one group around a whole number', exit_code=2) from None


def _version(out: Outcome, version, old, new, was_schema: dict, now_schema: dict) -> None:
    """A fresh database that differs from production's fresh one is a schema change, and needs a higher number."""
    if not any(dbfile.diff(was_schema, now_schema, "production", "candidate")):
        return
    was, now = _number(old, version, False), _number(new, version, True)
    if was is not None and now <= was:
        out.blocking.append(f"the schema changed but the version in {version['file']} did not go up: it is {now} on "
                            f"the candidate and {was} on production")
        out.schema_ok = False
    else:
        out.schema.append(f"The schema changed and the version went from {'none' if was is None else was} to {now}.")


def rehearse(work, old, new, commands, snapshot=None, allow=(), version=None, hide=()) -> Outcome:
    """commands is database.rehearse: setup, open and seed. snapshot is a real database to rehearse on a
    copy of; it is read with the backup API and never opened by any command. allow names tables that
    may lose rows. version is database.version: the file and pattern that hold the schema version. hide
    names environment variables that are unset for every command, such as the ones that hold the real
    databases' URLs, so code that reads them cannot reach a real database."""
    work, out = Path(work), Outcome()
    unset = " ".join(name for name in hide if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name))
    if unset:
        commands = {key: f"unset {unset}; {line}" if line.strip() else line for key, line in commands.items()}
    work.mkdir(parents=True, exist_ok=True)
    a, b, c = work / "production.db", work / "upgraded.db", work / "fresh.db"
    opens = commands["open"]
    if commands["setup"].strip():
        for checkout, whose in ((old, "production's"), (new, "the candidate's")):
            _must(commands["setup"], checkout, work / "unused.db", SETUP_TIMEOUT, f"setup failed in {whose} checkout")
    if snapshot is not None:
        dbfile.copy(snapshot, a)
        if version and version.get("file"):  # the copy is not what production's code makes fresh
            _must(opens, old, work / "fresh-production.db", OPEN_TIMEOUT,
                  "production's code could not create its database")
    else:
        _must(opens, old, a, OPEN_TIMEOUT, "production's code could not create its database")
        _made(a, "production's code")
        if commands["seed"].strip():
            _must(commands["seed"], old, a, SEED_TIMEOUT, "the seed command failed")
    before, sick, had = dbfile.row_counts(a), set(dbfile.health(a, limit=None)), dbfile.user_version(a)
    dbfile.copy(a, b)
    upgrade = _run(opens, new, b, OPEN_TIMEOUT, "the candidate's code opening a copy of production's database")
    fresh = _run(opens, new, c, OPEN_TIMEOUT, "the candidate's code creating a fresh database")
    if not fresh.ok:
        out.blocking.append(f"the candidate's code cannot open a database at all (exit {fresh.code}): {_said(fresh)}")
        out.schema_ok, out.schema = False, ["No. The candidate's code cannot create a fresh database."]
        out.data_ok, out.data = False, ["No. The candidate's code does not run."]
        return out
    _made(c, "the candidate's code")
    if not upgrade.ok:
        out.blocking.append("the candidate's code could not open a copy of production's database "
                            f"(exit {upgrade.code}): {_said(upgrade)}")
        out.schema = ["Not known. The upgrade did not finish, so there is nothing to compare."]
        out.data_ok, out.data = False, ["No. The upgrade stops on the database production has."]
        return out
    fresh_is = dbfile.schema(c)
    differs, notes = dbfile.diff(fresh_is, dbfile.schema(b), "a fresh database", "the upgraded database",
                                 extra_ok=snapshot is not None)
    out.blocking += differs
    out.warnings += notes
    out.schema_ok = not differs
    out.schema = ["Yes. Production's database, opened with the candidate's code, has the same tables, columns, "
                  "keys, indexes, triggers and views as one the candidate's code makes fresh." if out.schema_ok else
                  f"No. The upgraded database differs from a fresh one in {len(differs)} way{'s' * (len(differs) != 1)}."]
    sqlite.moved(out, before, sick, b, allow, HINT)
    after = dbfile.user_version(b)
    if after < had:
        out.blocking.append(f"the upgrade left user_version at {after}, below the {had} production's database had")
        out.data_ok = False
    _guard(out, opens, old, b, work)
    if version and version.get("file"):
        was = a if snapshot is None else _made(work / "fresh-production.db", "production's code")
        _version(out, version, old, new, dbfile.schema(was), fresh_is)
    return out
