"""postgres through psql: which migrations a live database says it applied, compared with the ref that
database should be at. psql runs one query inside a read-only transaction, so nothing here can change a
database. The migrations are not rehearsed: there is no copy of a postgres database to run them on."""
import os
from urllib.parse import unquote, urlsplit, urlunsplit

from .. import CmemError, proc
from . import Outcome, migrations

QUERY = "SELECT version FROM schema_migrations ORDER BY 1"  # used when "database.applied" is not set
TIMEOUT = 60  # seconds for one query; a psql that hangs is a check that could not run


class PsqlError(CmemError):
    """psql could not answer: exit 3, never "no drift"."""


def binary() -> str:
    return os.environ.get("CMEM_PUSH_PSQL") or "psql"


def _connection(url: str) -> tuple[str, dict]:
    """The URL with its password moved into PGPASSWORD, so it is not in the process list for others to read."""
    try:
        parts = urlsplit(url)
        password = parts.password
    except ValueError:
        password = None
    if password is None:
        return url, {}
    user, _, host = parts.netloc.rpartition("@")
    return urlunsplit(parts._replace(netloc=f"{user.partition(':')[0]}@{host}")), {"PGPASSWORD": unquote(password)}


def _hidden(text: str, *secrets) -> str:
    """The last lines of what psql said, with the URL and password taken out."""
    for secret in sorted(filter(None, secrets), key=len, reverse=True):
        text = text.replace(secret, "(hidden)")
    return " ".join(text.strip().splitlines()[-3:])


def applied(url: str, query: str, setting: str) -> list[str]:
    """The first column of what the database at url answers to query, one value per row. setting is
    where the URL came from; errors name it and never the URL."""
    target, env = _connection(url)
    result = proc.run([binary(), "-X", "-w", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c",
                       f"BEGIN TRANSACTION READ ONLY; {query}", "-d", target], env=env or None, timeout=TIMEOUT)
    if result.missing:
        raise PsqlError(f"psql was not found ({binary()}), so the database in {setting} could not be read")
    if not result.ok:
        said = _hidden(result.err or result.out, url, target, env.get("PGPASSWORD"), unquote(urlsplit(target).netloc))
        raise PsqlError(f"psql could not read the applied migrations from the database in {setting}: {said}. "
                        'The query is "database.applied".')
    return [line.split("|")[0].strip() for line in result.out.splitlines() if line.strip()]


def check(found: migrations.Set, staging_url, production_url, query, settings) -> Outcome:
    """Live drift for both databases. settings names the two environment variables, staging's first. A
    URL that is not set is skipped with a warning; one that is set and cannot be read raises PsqlError."""
    out, checked = Outcome(), 0
    sides = (("staging's live database", staging_url, settings[0], found.candidate, "the candidate"),
             ("production's live database", production_url, settings[1], found.production, "production"))
    for who, url, setting, names, whose in sides:
        if not url:
            out.warnings.append(f"{who} was not checked for drift: {setting} is not set")
            continue
        drifted = migrations.drift(names, applied(url, query or QUERY, setting), who, whose)
        out.blocking += drifted
        checked += 1
        out.schema.append(f"{who[0].upper()}{who[1:]} " + (f"is not at {whose}'s migrations." if drifted else
                                                           f"has applied exactly {whose}'s migrations."))
    if out.blocking:
        out.schema_ok = False
    elif checked == len(sides):
        out.schema_ok = True
    out.schema.insert(0, {True: "Yes, as far as applied migrations show.", False: "No.",
                          None: "Not known. Not every live database was checked."}[out.schema_ok])
    out.warnings.append("the pending migrations were not rehearsed: with postgres there is no copy of the data "
                        "to run them on, so run them on staging first")
    out.data = ["Not known. With postgres the migrations are compared, not run."]
    return out
