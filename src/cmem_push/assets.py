"""The checkout this code runs from, and the files that ship beside the code in it."""
from pathlib import Path

from . import CmemError, gitio

ROOT = Path(__file__).resolve().parents[2]  # src/cmem_push/assets.py is two folders below the checkout


def checkout() -> Path:
    """The git checkout this code runs from. A copy outside one (a package install) raises, exit 2."""
    try:
        if gitio.root(ROOT).resolve() == ROOT.resolve():  # a copy inside someone else's repo is not a checkout of ours
            return ROOT
    except gitio.GitError as exc:
        if exc.exit_code != 2:  # git itself is missing or failed: blocked, not "no checkout"
            raise
    raise CmemError(f"this copy of cmem-push ({ROOT}) is not a git checkout of the tool", exit_code=2)


def folder(name: str) -> Path:
    """A folder that ships beside the code: skills, templates, recipes. A copy without it is blocked, exit 3."""
    path = ROOT / name
    if not path.is_dir():
        raise CmemError(f"this copy of cmem-push has no {name} folder ({path}): install it again with "
                        "`cmem-push install`")
    return path
