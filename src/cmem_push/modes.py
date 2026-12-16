"""Full or advisory: what the actor may change on the repo. A command asks before it changes anything
on GitHub. Full (admin, maintain or write) does the work. Advisory (triage, read or none) still reads,
checks, scores and records, and changes nothing. A permission that could not be read is an error."""
from . import CmemError, gh

FULL, ADVISORY = "full", "advisory"
_FULL = ("admin", "maintain", "write")
_ADVISORY = ("triage", "read", "none")
_OWN = (("admin", "admin"), ("maintain", "maintain"), ("push", "write"), ("triage", "triage"), ("pull", "read"))


def permission(slug, actor) -> str:
    """The actor's permission on the repo: admin, maintain, write, triage, read or none."""
    if not slug:
        raise CmemError("this repo has no GitHub origin, so nobody's permission on it can be read")
    if not actor:
        raise CmemError("cannot tell who is running the command, so their permission cannot be read")
    try:
        level = gh.permission(slug, actor)
    except gh.GhError as refused:
        level = _own(slug, actor, refused)
    if level not in _FULL + _ADVISORY:
        raise CmemError(f"cannot tell what {actor} may do on {slug}: GitHub reported the permission {level!r}")
    return level


def _own(slug, actor, refused) -> str:
    """GitHub refuses the collaborator call (HTTP 403) to an account without push access, which is every
    contributor on someone else's repo. What the repo says about the signed-in account settles it, when
    that account is the actor. Anything else stays the error it was."""
    if "HTTP 403" not in refused.stderr or gh.current_user().lower() != str(actor).lower():
        raise refused
    found = gh.api(f"repos/{gh._repo(slug)}")
    own = found.get("permissions") if isinstance(found, dict) else None
    if not isinstance(own, dict) or "push" not in own or not all(isinstance(value, bool) for value in own.values()):
        raise gh.GhError(f"cannot tell what {actor} may do on {slug}: GitHub gave no permissions for the "
                         "signed-in account")
    return next((level for key, level in _OWN if own.get(key)), "none")


def mode(slug, actor) -> str:
    """"full" or "advisory". Raises CmemError (exit 3) when the permission cannot be read."""
    return FULL if permission(slug, actor) in _FULL else ADVISORY


def require_full(slug, actor, what) -> None:
    """Stop a command that exists to change something (stage, promote, resolve --push, triage --apply)."""
    level = permission(slug, actor)
    if level not in _FULL:
        raise CmemError(f"{what} needs write permission on {slug}: {actor} has {level}. Nothing was changed.")
