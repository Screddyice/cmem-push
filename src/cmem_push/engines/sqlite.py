"""The sqlite rehearsal. A is production's database, B is a copy of A with the pending migrations run on
it, and C is a database built fresh from the candidate's migrations. B must match C, keep A's rows and
pass sqlite's own checks. Foreign keys are enforced while a pending migration runs and not while an
old one is replayed, which is sqlite's default and how A came to be. Everything happens in scratch
files in the work folder."""
import re
import sqlite3
from pathlib import Path

from .. import CmemError
from . import Outcome, dbfile

NAME_IT = 'If that is meant, name the table in "database.data_checks".'
BUILT, LIVE = "what production's migrations build", "production's live database"
FRESH, STAGING = "what the candidate's migrations build", "staging's live database"


def location(url, root, setting) -> Path:
    """The file a sqlite database URL names: a path, or sqlite: or file: in front of one. A relative path
    is inside the repo. setting is where the URL came from; the URL itself is never repeated."""
    path = re.sub(r"^(sqlite|file):(//(?=/))?", "", str(url).strip()).partition("?")[0]
    if not path or path.startswith(":") or re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", path):
        raise CmemError(f"{setting} must be the path of a sqlite file, or sqlite: or file: in front of one",
                        exit_code=2)
    return Path(root) / Path(re.sub(r"^/+", "/", path)).expanduser()


def _no_attach(action, *_):
    """A migration under rehearsal may not open another database file: that is the one way plain SQL
    could reach outside the scratch folder."""
    return sqlite3.SQLITE_DENY if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH) else sqlite3.SQLITE_OK


def build(path, steps, foreign_keys=True) -> tuple[str, str] | None:
    """Run each (name, sql) in order on the database at path, creating the file when it is not there.
    foreign_keys is True, False, or the names of the steps that run with foreign keys enforced.
    Returns None, or (name, why) for the first step that fails; nothing after it is run."""
    with dbfile.opened(path, write=True) as conn:
        conn.set_authorizer(_no_attach)
        for name, sql in steps:
            enforced = foreign_keys if isinstance(foreign_keys, bool) else name in foreign_keys
            conn.execute(f"PRAGMA foreign_keys = {'ON' if enforced else 'OFF'}")
            try:
                conn.executescript(sql)
            except sqlite3.Error as exc:
                denied = "not authorized" in str(exc)
                return name, "it attaches another database file, which a rehearsal does not allow" if denied else str(exc)
            if conn.in_transaction:
                return name, "it leaves a transaction open"
    return None


def _live(out: Outcome, found, who: str, builds: str) -> None:
    """Add what a live database's comparison found, and one sentence about it."""
    out.blocking += found[0]
    out.warnings += found[1]
    if found[0]:
        out.schema_ok = False
    out.schema.append(f"{who} differs from what {builds} in {len(found[0])} way{'s' * (len(found[0]) != 1)}."
                      if found[0] else f"{who} has everything {builds}.")


def _rows(count: int) -> str:
    return f"{count} row" + "s" * (count != 1)


def _upgraded(fresh: dict, upgraded: dict, known: set) -> tuple[list, list]:
    """How B differs from C, without what production's live database already differed in (known, in the
    BUILT and LIVE wording). That is drift, not something the upgrade did, and it is reported once."""
    twins = dbfile.diff(fresh, upgraded, BUILT, LIVE)
    said = dbfile.diff(fresh, upgraded, "a fresh database", "the upgraded database")
    return tuple([line for line, twin in zip(said[kind], twins[kind]) if twin not in known] for kind in (0, 1))


def moved(out: Outcome, before: dict, sick: set, b, allow, hint: str, idle: str = "") -> None:
    """Answer "will the data migrate?" on out. before and sick are A's row counts and health problems, b is
    the upgraded copy. A table that lost rows blocks unless allow names it, and so does damage A did not
    have. hint says how to get rows when there were none; idle is the answer when nothing was run."""
    after, lost = dbfile.row_counts(b), []
    for table, had in before.items():
        has = after.get(table)
        if (has or 0) >= had:
            continue
        if table in allow:
            out.data.append(f"Table {table} went from {_rows(had)} to {has or 0}, which "
                            '"database.data_checks" allows.')
        else:
            lost.append(f"table {table} had {_rows(had)} before the upgrade and "
                        f"{'is gone' if has is None else f'has {has}'} after. {NAME_IT}")
    problems = dbfile.health(b, limit=None)
    new = dbfile.capped([line for line in problems if line not in sick], "new")
    out.warnings += [f"already in production's data: {line}" for line in
                     dbfile.capped([line for line in problems if line in sick], "such")]
    out.blocking += lost + new
    total, tables = sum(before.values()), len(before)
    if lost or new:
        out.data_ok = False
        out.data.insert(0, "No. Rows were lost or left broken by the upgrade.")
    elif idle:
        out.data_ok = True
        out.data.insert(0, idle)
    elif not total:
        out.warnings.append(f"the rehearsal ran on empty tables, so it says nothing about real rows. {hint}")
        out.data.insert(0, "Not known. The upgrade ran, but on empty tables.")
    else:
        out.data_ok = True
        out.data.insert(0, f"Yes. All {_rows(total)} in {tables} table{'s' * (tables != 1)} were still there after "
                           "the upgrade, and the integrity and foreign key checks found nothing new.")


def rehearse(work, production, candidate, pending, seed="", allow=(), source=None, staging=None) -> Outcome:
    """production and candidate are [(file name, sql)] in running order; pending names the ones only the
    candidate has. seed is SQL that adds rows to A; allow names tables that may lose rows. source is the
    real production database: A is then a copy of it and the seed is not used. staging is staging's real
    database, whose schema is compared with C."""
    work, out = Path(work), Outcome()
    work.mkdir(parents=True, exist_ok=True)
    a, b, c = work / "production.db", work / "upgraded.db", work / "fresh.db"
    built = a if source is None else work / "expected.db"
    failed = build(built, production, foreign_keys=False)
    if failed:
        raise dbfile.DbError(f"production's own migration {failed[0]} does not run on an empty database "
                             f"({failed[1]}), so there is nothing to rehearse on")
    failed = build(a, [("seed", seed)], foreign_keys=False) if seed.strip() and source is None else None
    if failed:
        raise dbfile.DbError(f"the seed data does not load into production's schema ({failed[1]})")
    drift = ([], [])
    if source is not None:
        dbfile.copy(source, a)
        drift = dbfile.diff(dbfile.schema(built), dbfile.schema(a), BUILT, LIVE, extra_ok=True)
    before, sick = dbfile.row_counts(a), set(dbfile.health(a, limit=None))
    dbfile.copy(a, b)
    upgrade = build(b, [step for step in candidate if step[0] in set(pending)])
    fresh = build(c, candidate, foreign_keys=set(pending))  # the same rules each migration ran under in A and B
    if upgrade and upgrade == fresh:
        out.blocking.append(f"migration {upgrade[0]} does not run: {upgrade[1]}")
    else:
        if upgrade:
            out.blocking.append(f"migration {upgrade[0]} fails on production's data: {upgrade[1]}")
        if fresh:
            out.blocking.append(f"the candidate's migrations do not build a fresh database: {fresh[0]} fails "
                                f"({fresh[1]})")
    if fresh:
        out.schema_ok, out.schema = False, ["No. The candidate's migrations do not build a fresh database."]
    elif upgrade:
        out.schema = ["Not known. The upgrade did not finish, so there is nothing to compare."]
    else:
        differs, notes = _upgraded(dbfile.schema(c), dbfile.schema(b), {*drift[0], *drift[1]})
        out.blocking += differs
        out.warnings += notes
        out.schema_ok = not differs
        after = f"After the {len(pending)} pending migration{'s' * (len(pending) != 1)}, production's database"
        out.schema = [f"Yes. {after} has the same tables, columns, keys, indexes, triggers and views as one "
                      "built fresh from the candidate's migrations." if out.schema_ok else
                      f"No. {after} differs from a fresh one in {len(differs)} way{'s' * (len(differs) != 1)}."]
    if source is not None:
        _live(out, drift, "Production's live database", "its migrations build")
    if staging is not None and fresh:
        out.warnings.append("staging's live database was not compared: the candidate's migrations do not build "
                            "a database to compare it with")
    elif staging is not None:
        real = dbfile.schema(dbfile.copy(staging, work / "staging.db"))
        _live(out, dbfile.diff(dbfile.schema(c), real, FRESH, STAGING, extra_ok=True), "Staging's live database",
              "the candidate's migrations build")
    if upgrade:
        out.data_ok, out.data = False, [f"No. Migration {upgrade[0]} stops on the rows production has."]
        return out
    moved(out, before, sick, b, allow, 'Set "database.seed" or give it a production database to copy.',
          "" if pending else "Yes. No migrations are pending, so the data is not touched.")
    return out
