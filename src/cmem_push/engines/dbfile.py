"""sqlite files for the database rehearsal: consistent copies, the schema as facts, row counts and health.

A real database is only ever opened read-only, and a copy is always made with sqlite's backup API, which
reads through the write-ahead log. A raw file copy can miss committed rows or catch a half-written page.
"""
import contextlib
import hashlib
import re
import sqlite3
from pathlib import Path
from urllib.parse import quote

from .. import CmemError

LISTED = 20  # how many problems of one kind are spelled out before "and N more"
_KINDS = {"index": "indexes", "trigger": "triggers", "view": "views"}


class DbError(CmemError):
    """A database step could not run: exit 3, never a pass."""


@contextlib.contextmanager
def opened(path, write=False):
    """A connection to the sqlite file at path, read-only unless write. A read-only connection cannot
    create or change the file. A sqlite error inside the block comes out as DbError, naming the file."""
    path = Path(path)
    if not write and not path.is_file():
        raise DbError(f"no database file at {path}")
    try:
        conn = sqlite3.connect(f"file:{quote(str(path))}?mode={'rwc' if write else 'ro'}", uri=True, timeout=30,
                               isolation_level=None)
    except sqlite3.Error as exc:
        raise DbError(f"cannot open the database {path}: {exc}") from None
    try:
        yield conn
    except sqlite3.Error as exc:
        raise DbError(f"sqlite failed on {path}: {exc}") from None
    finally:
        conn.close()


def copy(source, target) -> Path:
    """A consistent copy of source at target, through the backup API. source is opened read-only and is
    never changed; target must not exist yet."""
    target = Path(target)
    if target.exists():
        raise DbError(f"refusing to copy a database over {target}: it already exists")
    with opened(source) as src:
        src.execute("PRAGMA schema_version").fetchone()  # not a database: say so about the source
        with opened(target, write=True) as dst:
            src.backup(dst)
    return target


def _quoted(name) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _plain(sql) -> str:
    """CREATE text with the differences that mean nothing taken out: spacing, IF NOT EXISTS, name quotes."""
    sql = re.sub(r"\s+", " ", sql or "").strip()
    sql = re.sub(r"(?i)^(create [a-z ]*?(?:table|index|trigger|view)) if not exists", r"\1", sql)
    return re.sub(r'["`\[\]]', "", re.sub(r"\s*([(),])\s*", r"\1", sql))


def _tables(conn) -> list[tuple[str, str]]:
    return conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' "
                        r"AND name NOT LIKE 'sqlite\_%' ESCAPE '\' ORDER BY name").fetchall()


def _virtual(sql) -> bool:
    return (sql or "").lstrip().upper().startswith("CREATE VIRTUAL")


def schema(path) -> dict:
    """What the database is made of. Tables are read as facts (columns, foreign keys, unique sets) so an
    upgraded table and a freshly created one compare equal when they are; a virtual table, an index, a
    trigger and a view are compared by their CREATE text."""
    found = {"tables": {}, "indexes": {}, "triggers": {}, "views": {}}
    with opened(path) as conn:
        for name, sql in _tables(conn):
            table = found["tables"][name] = {"sql": _plain(sql), "virtual": _virtual(sql), "columns": {},
                                             "order": [], "foreign_keys": [], "unique": []}
            if table["virtual"]:  # its module may not be loaded here, so nothing is asked of it
                continue
            for _, column, kind, notnull, default, key, hidden in conn.execute(f"PRAGMA table_xinfo({_quoted(name)})"):
                said = " ".join(filter(None, [kind.upper(), "NOT NULL" * bool(notnull),
                                              f"DEFAULT {default}" * (default is not None),
                                              f"PRIMARY KEY({key})" * bool(key), "GENERATED" * (hidden > 1)]))
                table["columns"][column] = said or "no type"
                table["order"].append(column)
            table["foreign_keys"] = sorted(tuple(map(str, row[2:7])) for row in
                                           conn.execute(f"PRAGMA foreign_key_list({_quoted(name)})"))
            for _, index, _, origin, _ in conn.execute(f"PRAGMA index_list({_quoted(name)})").fetchall():
                if origin != "c":  # made by a UNIQUE or PRIMARY KEY constraint, so it has no CREATE text
                    table["unique"].append(tuple(row[2] for row in conn.execute(f"PRAGMA index_info({_quoted(index)})")))
            table["unique"].sort()
        for kind, name, sql in conn.execute("SELECT type, name, sql FROM sqlite_master WHERE type != 'table' "
                                            "AND sql IS NOT NULL ORDER BY name"):
            found[_KINDS[kind]][name] = _plain(sql)
    return found


def diff(expected: dict, actual: dict, expected_name: str, actual_name: str, extra_ok=False) -> tuple[list, list]:
    """(blocking, warnings) between two schema() results, in plain words. With extra_ok, something only
    actual has is a warning: a live database may hold tables its migrations do not define."""
    blocking, warnings = [], []
    extra = warnings if extra_ok else blocking

    def sides(label, name, ours, theirs) -> bool:
        if ours is None:
            extra.append(f"{label} {name} is in {actual_name} but not in {expected_name}")
        elif theirs is None:
            blocking.append(f"{label} {name} is in {expected_name} but not in {actual_name}")
        return ours is not None and theirs is not None

    for name in sorted({*expected["tables"], *actual["tables"]}):
        ours, theirs = expected["tables"].get(name), actual["tables"].get(name)
        if not sides("table", name, ours, theirs):
            continue
        if ours["virtual"] or theirs["virtual"]:
            if ours["sql"] != theirs["sql"]:
                blocking.append(f"table {name} differs: {expected_name} has `{ours['sql']}`, "
                                f"{actual_name} has `{theirs['sql']}`")
            continue
        before = len(blocking) + len(extra)
        for column in sorted({*ours["columns"], *theirs["columns"]}):
            one, two = ours["columns"].get(column), theirs["columns"].get(column)
            if sides("column", f"{name}.{column}", one, two) and one != two:
                blocking.append(f"column {name}.{column} differs: {expected_name} has {one}, {actual_name} has {two}")
        for what, key in (("foreign keys", "foreign_keys"), ("unique constraints", "unique")):
            if ours[key] != theirs[key]:
                blocking.append(f"table {name}: {what} differ: {expected_name} has {ours[key]}, "
                                f"{actual_name} has {theirs[key]}")
        if len(blocking) + len(extra) > before:
            continue
        if ours["order"] != theirs["order"]:
            warnings.append(f"table {name}: the columns are in a different order ({', '.join(ours['order'])} in "
                            f"{expected_name}, {', '.join(theirs['order'])} in {actual_name})")
        elif ours["sql"] != theirs["sql"]:
            warnings.append(f"table {name}: the CREATE TABLE text differs although the columns and keys read the "
                            f"same (a CHECK constraint, or only the wording): `{ours['sql']}` in {expected_name}, "
                            f"`{theirs['sql']}` in {actual_name}")
    for label, kind in (("index", "indexes"), ("trigger", "triggers"), ("view", "views")):
        for name in sorted({*expected[kind], *actual[kind]}):
            ours, theirs = expected[kind].get(name), actual[kind].get(name)
            if sides(label, name, ours, theirs) and ours != theirs:
                blocking.append(f"{label} {name} differs: {expected_name} has `{ours}`, {actual_name} has `{theirs}`")
    return blocking, warnings


def row_counts(path) -> dict[str, int]:
    """Rows in every ordinary table. A virtual table keeps its rows in ordinary tables of its own."""
    with opened(path) as conn:
        return {name: conn.execute(f"SELECT count(*) FROM {_quoted(name)}").fetchone()[0]
                for name, sql in _tables(conn) if not _virtual(sql)}


def content_hashes(path) -> dict[str, str]:
    """One hash per ordinary table over all its rows, whatever order they come in."""
    hashes = {}
    with opened(path) as conn:
        names = [name for name, sql in _tables(conn) if not _virtual(sql)]
        conn.text_factory = bytes  # text that is not UTF-8 is still content
        for name in names:
            total = 0
            for row in conn.execute(f"SELECT * FROM {_quoted(name)}"):
                total = (total + int.from_bytes(hashlib.sha256(repr(row).encode()).digest(), "big")) % (1 << 256)
            hashes[name] = f"{total:064x}"
    return hashes


def capped(problems: list[str], what: str, limit=LISTED) -> list[str]:
    """The first few problems of one kind, then a count of the rest."""
    more = len(problems) - limit
    return problems[:limit] + ([f"and {more} more {what} problems"] if more > 0 else [])


def health(path, limit=LISTED) -> list[str]:
    """What integrity_check and foreign_key_check find. An empty list means the file is sound. limit caps
    how many of each kind are spelled out; None gives every one."""
    with opened(path) as conn:
        damage = [f"integrity check: {row[0]}" for row in conn.execute("PRAGMA integrity_check") if row[0] != "ok"]
        keys = [f"foreign key check: row {rowid} of {table} points at a row that is not in {parent}"
                for table, rowid, parent, _ in conn.execute("PRAGMA foreign_key_check")]
    if limit is None:
        return damage + keys
    return capped(damage, "integrity", limit) + capped(keys, "foreign key", limit)


def user_version(path) -> int:
    with opened(path) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]
