"""The staging-to-production review: is the schema right, will the data migrate, and what could fail.

run_preflight reads both refs from git objects and works on scratch copies in a temporary folder. It never
writes to a real database, and a check that could not run raises (exit 3) instead of passing."""
import contextlib
import os
import re
import sqlite3
import tempfile
from pathlib import Path

from . import CmemError, gitio
from .engines import Outcome, app, dbfile, migrations, postgres, sqlite
from .report import Report

CHECKED, SCHEMA, DATA, RISKS = "What was checked", "Is the schema right?", "Will the data migrate?", "What could fail?"
ENV_EXAMPLE = ".env.example"
_SETTING = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:=.*)?$")


def _blob(repo, ref, path) -> str | None:
    """A file as it is at ref, or None when it is not there. A file git lists and cannot read is an error."""
    if not gitio.git(repo, "ls-tree", "--full-tree", ref, "--", path):
        return None
    return gitio.git(repo, "cat-file", "blob", f"{ref}:{path}")


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" + "s" * (number != 1)


def _answer(lines: list[str]) -> str:
    """The answer on the first line, and what goes with it as a list under it."""
    return "\n".join([*lines[:1], *([""] if lines[1:] else []), *(f"- {line}" for line in lines[1:])])


def _candidate(repo, head, production, merge, to_ref) -> tuple[str | None, str, str]:
    """(what to read the candidate from, a sentence about it, what blocks). When production has moved on,
    a pull request is read as its merge into production; staging has to hold production already."""
    if gitio.is_ancestor(repo, production, head):
        return head, "", ""
    if not merge:
        return None, "", (f"{to_ref} has commits the candidate does not have, so it cannot be fast-forwarded. "
                          f"Merge {to_ref} into the candidate first; nothing else was checked.")
    merged = gitio.run(repo, "merge-tree", "--write-tree", production, head)
    if merged.code == 1:
        return None, "", (f"the candidate does not merge into {to_ref} without conflicts, so there is nothing to "
                          "check until it does.")
    if not merged.ok:
        raise gitio.GitError(f"git could not work out the merge of the candidate into {to_ref}: {merged.err.strip()}")
    return merged.out.split()[0], f" {to_ref} has moved on, so the candidate was read as it is once merged into it.", ""


def settings(text: str | None) -> set[str]:
    """The setting names an .env.example declares: NAME, NAME=value or export NAME=value, one per line."""
    return {found[1] for found in map(_SETTING.match, (text or "").splitlines()) if found}


GONE = ('"database.snapshot" names a file that is not on this machine, so the rehearsal used seeded data instead of '
        "real rows")


def _snapshot(database, repo) -> Path | None:
    """The real database "database.snapshot" names, or None when it is not set or not on this machine. The
    setting is committed for everyone, and a build machine has no real database: that is said, not fatal."""
    path = sqlite.location(database.snapshot, repo, '"database.snapshot"') if database.snapshot.strip() else None
    return path if path and path.is_file() else None


def _live(cfg, repo) -> tuple[Path | None, Path | None, str]:
    """The real sqlite databases to read, production's then staging's, and a sentence saying which."""
    database, found, said = cfg.database, [], []
    for who, setting in (("production", database.production_url_env), ("staging", database.staging_url_env)):
        url, source = os.environ.get(setting, "").strip(), setting
        path = sqlite.location(url, repo, source) if url else None
        if not url and who == "production":
            path, source = _snapshot(database, repo), '"database.snapshot"'
        found.append(path)
        said.append(f"{who}'s ({source})" if path else "")
    named = " and ".join(filter(None, said))
    return found[0], found[1], f"Live databases read: {named}." if named else "Live databases: none configured."


def _applied(path: Path, query: str, who: str) -> list[str]:
    try:
        with dbfile.opened(path) as conn:
            return [str(row[0]).strip() for row in conn.execute(query)]
    except (dbfile.DbError, sqlite3.Error) as exc:
        raise CmemError(f'"database.applied" could not be run on {who}: {exc}', exit_code=3) from None


def _query(database) -> str:
    """"database.applied": the query that lists the migrations a live database has applied, or ""."""
    query = database.get("applied", "")
    if not isinstance(query, str):
        raise CmemError('"database.applied" must be a string: the query that lists applied migrations', exit_code=2)
    return query.strip()


def _sqlite(cfg, repo, production, candidate, found, folder, work) -> tuple[Outcome, str]:
    database = cfg.database
    old = [(name, migrations.text(repo, production, folder, name)) for name in found.production]
    new = [(name, migrations.text(repo, candidate, folder, name)) for name in found.candidate]
    seed = ""
    if database.seed.strip():
        seed = next((text for text in (_blob(repo, production, database.seed), _blob(repo, candidate, database.seed))
                     if text is not None), None)
        if seed is None:
            raise CmemError(f'"database.seed" names {database.seed}, which is on neither ref', exit_code=2)
    source, staging, said = _live(cfg, repo)
    out = sqlite.rehearse(work, old, new, found.pending, seed=seed, allow=database.data_checks, source=source,
                          staging=staging)
    if source is None and database.snapshot.strip() and not os.environ.get(database.production_url_env, "").strip():
        out.warnings.append(GONE)
    query = _query(database)
    if query:
        for path, who, names, whose in ((source and work / "production.db", "production's live database",
                                         found.production, "production"),
                                        (staging and work / "staging.db", "staging's live database", found.candidate,
                                         "the candidate")):
            if path and path.exists():
                drifted = migrations.drift(names, _applied(path, query, who), who, whose)
                out.blocking += drifted
                out.schema_ok = False if drifted else out.schema_ok
    return out, said


def _app(cfg, repo, production, head, candidate, work) -> tuple[Outcome, str]:
    """The app engine, in clean checkouts of both sides that are removed again whatever happens. A candidate
    that is a merge result is the head's checkout with the merged tree read into it."""
    database, old, new = cfg.database, work / "production", work / "candidate"
    snapshot = _snapshot(database, repo)
    try:
        gitio.worktree_add(repo, old, production)
        gitio.worktree_add(repo, new, head)
        if candidate != head:
            gitio.git(new, "read-tree", "--reset", "-u", candidate)
        out = app.rehearse(work / "databases", old, new, database.rehearse, snapshot=snapshot,
                           allow=database.data_checks, version=database.version,
                           hide=(database.production_url_env, database.staging_url_env))
    finally:
        for path in (old, new):
            gitio.run(repo, "worktree", "remove", "--force", str(path))
        gitio.run(repo, "worktree", "prune")
    if snapshot is None and database.snapshot.strip():
        out.warnings.append(GONE)
    seeded = "seeded data" if database.rehearse.seed.strip() else "an empty database"
    on = 'a copy of "database.snapshot"' if snapshot else seeded
    return out, f"Database: app, with migrations that run when the app opens it. Rehearsed on {on}."


def _database(cfg, repo, production, head, candidate, work, step) -> tuple[Outcome, str]:
    """What the configured engine found, and a line for the "checked" section."""
    database, out = cfg.database, Outcome()
    if database.engine == "app":
        with step("database"):
            return _app(cfg, repo, production, head, candidate, work)
    folder = database.migrations
    if not folder.strip():
        none = 'Not checked. "database.migrations" is empty, which says this repo has no database.'
        out.schema, out.data = [none], [none]
        return out, "Database: none."
    with step("migration set"):
        old, new = migrations.listing(repo, production, folder), migrations.listing(repo, candidate, folder)
        found = migrations.compare(old or {}, new or {})
    if old is None and new is None:
        out.warnings.append(f'there is no {folder} folder on either side, so nothing about a database was checked. If '
                            'the migrations live elsewhere, set "database.migrations"; if there is no database, set '
                            'it to "".')
        none = f"Not checked. There is no {folder} folder."
        out.schema, out.data = [none], [none]
        return out, "Database: no migrations found."
    if new is None:
        out.blocking.append(f"the {folder} folder is on production but not on the candidate. Migrations that have "
                            "run are never removed.")
        out.schema_ok, out.schema, out.data = False, ["No. The candidate has no migrations folder."], ["Not checked."]
        return out, f"Database: {database.engine}."
    line = (f"Database: {database.engine}. Migrations in {folder}: {len(found.production)} on production, "
            f"{len(found.pending)} pending{' (' + ', '.join(found.pending) + ')' if found.pending else ''}.")
    with step("database"):
        if database.engine == "postgres":
            names = (database.staging_url_env, database.production_url_env)
            out = postgres.check(found, *(os.environ.get(name, "").strip() for name in names),
                                 _query(database), names)
        else:
            out, said = _sqlite(cfg, repo, production, candidate, found, folder, work)
            line += " " + said
    if found.blocking:
        out.schema_ok = False
        out.schema.insert(0, f"No. The migration set has {_count(len(found.blocking), 'problem')}: what production "
                             "ran must stay as it is, with new migrations after it.")
    out.blocking[:0], out.warnings[:0] = found.blocking, found.warnings
    out.pending = found.pending
    return out, line


def summary(report: Report) -> str:
    """One line for a commit status or a log."""
    if report.blocking:
        return (f"{_count(len(report.blocking), 'thing')} block{'s' * (len(report.blocking) == 1)} promotion: "
                f"{report.blocking[0]}")
    return "can go to production" + (f" ({_count(len(report.warnings), 'warning')})" * bool(report.warnings))


def run_preflight(config, from_ref, to_ref, *, merge=False, step=None) -> Report:
    """Can from_ref (staging, or a pull request's head) go to to_ref (production)? merge=True reads a
    candidate that production has moved past as its merge into production, which is how a pull request
    lands. step(name) is an optional context manager that times each part."""
    repo, step = config.repo, step or (lambda name: contextlib.nullcontext())
    head, production = (gitio.head_sha(repo, migrations.plain(ref)) for ref in (from_ref, to_ref))
    report = Report(sections={CHECKED: f"Candidate: {from_ref} at {head[:12]}. Production: {to_ref} at "
                                       f"{production[:12]}."})
    if head == production:
        report.sections[CHECKED] += " They are the same commit, so there is nothing to promote."
        return report
    candidate, note, blocked = _candidate(repo, head, production, merge, to_ref)
    if blocked:
        report.blocking.append(blocked)
        return report
    with tempfile.TemporaryDirectory(prefix="cmem-push-preflight-") as work:
        found, line = _database(config, repo, production, head, candidate, Path(work).resolve(), step)
    with step("settings"):
        new = sorted(settings(_blob(repo, candidate, ENV_EXAMPLE)) - settings(_blob(repo, production, ENV_EXAMPLE)))
    if new:
        found.warnings.append(f"production's {ENV_EXAMPLE} does not declare {', '.join(new)}. Set them in production "
                              "before promoting.")
    report.blocking, report.warnings = found.blocking, found.warnings
    report.sections[CHECKED] += f"{note} {line}"
    report.sections[SCHEMA], report.sections[DATA] = _answer(found.schema), _answer(found.data)
    risks = [f"{_count(len(report.blocking), 'thing')} block{'s' * (len(report.blocking) == 1)} promotion, listed "
             "under Blocking."] if report.blocking else []
    if report.warnings:
        risks.append(f"{_count(len(report.warnings), 'warning')} to read before promoting, listed under Warnings.")
    risks = risks or ["Nothing was found that blocks promotion or needs a look."]
    if found.pending:
        risks.append(f"Promotion runs {_count(len(found.pending), 'new migration')} on production: "
                     f"{', '.join(found.pending)}.")
    if new:
        risks.append(f"The new code reads settings production has not declared: {', '.join(new)}.")
    report.sections[RISKS] = _answer(risks)
    return report
