"""Recipes: a ready .cmem-push.json for one kind of repo, kept in recipes/<name>/ beside the code.

Each recipe folder holds the config, a README.md saying what it assumes, and recipe.json:

    {"about": "one line", "match": {"origin": ["owner/name globs"], "files": ["paths that must all exist"]}}

A recipe fits a repo when every key its match gives holds. A match with nothing in it fits no repo.
Recipes ship with the tool, so one that cannot be read is a broken install: blocked, exit 3.
"""
import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path

from . import CmemError, assets, config

FILE = "recipe.json"
MATCH = ("origin", "files")


@dataclass(frozen=True)
class Recipe:
    name: str
    folder: Path
    about: str
    match: dict

    @property
    def config(self) -> Path:
        return self.folder / config.FILE


def _load(folder: Path) -> Recipe:
    def broken(why: str) -> CmemError:
        return CmemError(f"the recipe {folder.name} ({folder}) is broken: {why}")
    try:
        data = json.loads((folder / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise broken(f"cannot read {FILE} ({exc})") from None
    match = data.get("match", {}) if isinstance(data, dict) else None
    if not isinstance(match, dict) or set(match) - set(MATCH) or not all(
            isinstance(match[key], list) and all(isinstance(item, str) and item for item in match[key]) for key in match):
        raise broken(f'{FILE} must be an object whose "match" has only "origin" and "files", each a list of strings')
    for path in match.get("files", []):
        if Path(path).is_absolute() or ".." in Path(path).parts:
            raise broken(f'"match.files" takes paths inside the repo, not {path!r}')
    if not (folder / config.FILE).is_file():
        raise broken(f"it has no {config.FILE}")
    return Recipe(folder.name, folder, str(data.get("about", "")).strip(), match)


def available() -> list[Recipe]:
    folders = sorted(path for path in assets.folder("recipes").iterdir() if path.is_dir())
    return [_load(folder) for folder in folders if not folder.name.startswith(".")]


def get(name: str) -> Recipe:
    """The recipe of that name. An unknown name is a usage error that lists the ones there are."""
    found = {recipe.name: recipe for recipe in available()}
    if name not in found:
        raise CmemError(f"no recipe named {name!r}: there is {', '.join(found) or 'none'}", exit_code=2)
    return found[name]


def fits(recipe: Recipe, repo: Path, slug: str | None) -> bool:
    origin, files = recipe.match.get("origin", []), recipe.match.get("files", [])
    if not (origin or files):
        return False
    if origin and not any(fnmatch.fnmatchcase((slug or "").lower(), glob.lower()) for glob in origin):
        return False
    return all((repo / path).exists() for path in files)


def matching(repo: Path, slug: str | None) -> list[Recipe]:
    return [recipe for recipe in available() if fits(recipe, repo, slug)]
