"""A copy of the real sqlite production database, made before a promotion changes anything."""
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from . import CmemError, config


def database(cfg) -> Path | None:
    """The production database this machine can reach: the sqlite file named by the environment variable
    database.production_url_env points at, as a path or with sqlite: or file: in front. None when that
    variable is not set, or the engine is postgres. The value is never repeated in a message."""
    name = cfg.database.production_url_env
    url = os.environ.get(name, "").strip() if name else ""
    if not url or cfg.database.engine == "postgres":
        return None
    path = re.sub(r"^(sqlite|file):(//(?=/))?", "", url).partition("?")[0]
    if not path or path.startswith(":") or re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", path):
        raise CmemError(f"{name} must be the path of a sqlite file, or sqlite: or file: in front of one. "
                        "Nothing was changed.", exit_code=2)
    found = Path(cfg.repo) / Path(re.sub(r"^/+", "/", path)).expanduser()
    if not found.is_file():
        raise CmemError(f"{name} names a production database that is not on this machine, so it cannot be backed up. "
                        "Nothing was changed.")
    return found


def folder(slug: str) -> Path:
    return config.home() / config.channel() / "backups" / slug.replace("/", "__")


def make(source: Path, slug: str, name: str) -> Path:
    """A checked copy of source under the state folder, readable by this user only. It is made with
    sqlite's backup API, which sees committed rows a plain file copy can miss. Source is opened read-only.
    Anything that goes wrong raises: a promotion never starts on a backup nobody could open."""
    target = folder(slug) / f"{name}.db"
    try:
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))  # never over an older backup
    except OSError as exc:
        raise CmemError(f"cannot write the backup {target}: {exc.strerror}. Nothing was changed.") from None
    try:
        with (closing(sqlite3.connect(f"file:{quote(str(source))}?mode=ro", uri=True, timeout=30)) as real,
              closing(sqlite3.connect(target)) as copy):
            real.execute("PRAGMA schema_version").fetchone()
            real.backup(copy)
            said = copy.execute("PRAGMA integrity_check(1)").fetchone()[0]
            if said != "ok":
                raise sqlite3.DatabaseError(f"the copy is damaged: {said}")
    except sqlite3.Error as exc:
        target.unlink(missing_ok=True)
        raise CmemError(f"the production database could not be backed up: {exc}. Nothing was changed.") from None
    return target
