"""Settings: .cmem-push.json merged over detected defaults, and the environment overrides."""
import copy
import json
import os
import re
import shutil
import tomllib
from pathlib import Path

from . import CmemError, gh, gitio

FILE = ".cmem-push.json"
CHANNELS = ("dev", "staging", "production")
# A branch name as git accepts it: no leading dash, no revision syntax (.. ~ ^ : @{), no glob or space.
_BRANCH = re.compile(r"^(?!-)(?!.*(?:\.\.|@\{|//))[^\s~^:?*\[\\]+(?<![./])$")

DEFAULTS = {
    "base": "",
    "production": "main",
    "commands": {"lint": "", "test": "", "e2e": ""},
    "limits": {"diff_bytes": 35000, "files": 50},
    "review": {"threshold": 0.8, "max_rounds": 3, "author": "claude", "hosted": True, "trusted_reviewers": [],
               "reviewers": {}},  # reviewer name -> what it is good at; empty keeps the review command's own
    "database": {"engine": "sqlite", "migrations": "migrations", "seed": "", "data_checks": [],
                 "staging_url_env": "STAGING_DATABASE_URL", "production_url_env": "PRODUCTION_DATABASE_URL"},
    "deploy": {"staging": "", "production": "", "smoke": {"staging": "", "production": ""}},
}


class ConfigError(CmemError):
    def __init__(self, message: str):
        super().__init__(message, exit_code=2)


class Config(dict):
    """A dict whose keys also read as attributes (cfg.review.threshold). cfg.repo is the repo root."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


_KINDS = ((bool, "true or false"), (int, "a whole number"), (float, "a number"), (str, "a string"),
          (list, "a list"), (dict, "an object"))


def _kind(value) -> str:
    return next((name for kind, name in _KINDS if isinstance(value, kind)), "null")


def _merge(base: dict, over: dict, where: str, prefix: str = "") -> Config:
    """over on top of base. A key the defaults know must keep its type; any other key passes through."""
    out = Config()
    for key in [*base, *(k for k in over if k not in base)]:
        default, value = base.get(key), over.get(key, base.get(key))
        wanted, got = _kind(default), _kind(value)
        if key in base and got != wanted and not (isinstance(default, float) and got == "a whole number"):
            raise ConfigError(f'{where}: "{prefix}{key}" must be {wanted}')
        if key in base and isinstance(default, list) and not all(isinstance(i, str) and i.strip() for i in value):
            raise ConfigError(f'{where}: "{prefix}{key}" must be a list of names')
        if isinstance(value, dict):
            value = _merge(default if key in base else {}, over.get(key, {}), where, f"{prefix}{key}.")
        out[key] = value
    return out


def _no_method_names(value, where: str, path: Path) -> None:
    """Refuse a key, at any depth, that reads back as a dictionary method (cfg.commands.items)."""
    if isinstance(value, dict):
        for name, inner in value.items():
            here = f"{where}.{name}" if where else name
            if hasattr(dict, name):
                raise ConfigError(f'{path}: "{here}" cannot be used as a name here; pick another')
            _no_method_names(inner, here, path)
    elif isinstance(value, list):
        for at, inner in enumerate(value):
            _no_method_names(inner, f"{where}[{at}]", path)


def load(repo) -> Config:
    """The repo's config. Missing keys get defaults; base and commands are detected when not set."""
    root = gitio.root(repo)
    path, data = root / FILE, {}
    if path.exists() or path.is_symlink():  # a link that points nowhere is there, and cannot be read
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:  # a folder of that name, or a file this user may not read
            raise ConfigError(f"{path}: cannot read it ({exc.strerror})") from None
        except ValueError as exc:
            raise ConfigError(f"{path}: invalid JSON ({exc})") from None
        if not isinstance(data, dict):
            raise ConfigError(f"{path}: must be a JSON object")
    _no_method_names(data, "", path)
    if "repo" in data:  # cfg.repo is the root this tool found; the file must not offer a second answer
        raise ConfigError(f'{path}: "repo" cannot be set; it is always the repository the command runs in')
    cfg = _merge(copy.deepcopy(DEFAULTS), data, str(path))
    cfg.repo = root  # an attribute, not a key: the settings stay JSON and a key in the file cannot replace it
    for key in ("base", "production"):  # these become git arguments: a branch name, not an option or a revision
        if not (_is_branch(root, cfg[key]) or (key == "base" and cfg[key] == "")):
            raise ConfigError(f'{path}: "{key}" must be a branch name')
    for who, what in cfg["review"]["reviewers"].items():  # free-form keys, so _merge cannot type them
        if not (who.strip() and isinstance(what, str) and what.strip()):
            raise ConfigError(f'{path}: "review.reviewers" maps a reviewer name to a line of text about it')
    if not 0 < cfg["review"]["threshold"] <= 1:  # also stops NaN and Infinity, which Python's JSON reads
        raise ConfigError(f'{path}: "review.threshold" must be above 0 and at most 1')
    for section, key in (("review", "max_rounds"), ("limits", "diff_bytes"), ("limits", "files")):
        if cfg[section][key] < 1:  # zero or less would switch the gate off
            raise ConfigError(f'{path}: "{section}.{key}" must be 1 or more')
    if not cfg["base"]:
        cfg["base"] = _detect_base(root, cfg["production"])
        if not _is_branch(root, cfg["base"]):  # the remote chose this name; it becomes a git argument too
            raise ConfigError(f'{root}: the default branch "{cfg["base"]}" is not a usable branch name; '
                              f'set "base" in {FILE}')
    given = data.get("commands", {})
    for name, command in cfg["commands"].items():
        if not isinstance(command, str):  # a command the defaults do not name is still a command line
            raise ConfigError(f'{path}: "commands.{name}" must be a string')
        cfg["commands"][name] = command.strip()
    # "" written on purpose means "no such command here". Only spaces is a slip: detect, as for a missing key.
    unset = [name for name in DEFAULTS["commands"] if name not in given or (given[name] and not given[name].strip())]
    cfg["commands"].update(_detect_commands(root, unset))
    return cfg


def _detect_base(root: Path, production: str) -> str:
    if gitio.ref_exists(root, "origin/staging"):
        return "staging"
    asked = gitio.run(root, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    if asked.code not in (0, 1):  # 1 is git's "there is none"; anything else is git failing: blocked, exit 3
        raise gitio.GitError(f"{root}: cannot read the default branch: {asked.err.strip() or asked.code}")
    return asked.out.strip().removeprefix("origin/") or production


def _is_branch(root: Path, name: str) -> bool:
    """A name git accepts as a branch and nothing else: not HEAD, not @, not a revision or a refspec."""
    if not _BRANCH.match(name) or name == "@" or re.fullmatch(r"(?:[A-Z]+_)*HEAD", name):
        return False  # HEAD, FETCH_HEAD, ORIG_HEAD...: git reads those from .git before any branch
    asked = gitio.run(root, "check-ref-format", f"refs/heads/{name}")  # .lock, a leading dot, a control char
    if asked.code not in (0, 1):  # git could not answer: that is a blocked run, not a bad name
        raise gitio.GitError(f"{root}: cannot check the branch name {name!r}: {asked.err.strip() or asked.code}")
    return asked.ok


def _read(path: Path) -> str:
    if path.is_dir():  # a folder of that name is not "no such file": detection must not pass over it
        raise ConfigError(f"{path}: is a folder, not a file")
    try:
        return path.read_text(encoding="utf-8") if path.is_file() or path.is_symlink() else ""
    except OSError as exc:  # there, but this user may not read it: say so, do not detect as if it were absent
        raise ConfigError(f"{path}: cannot read it ({exc.strerror})") from None
    except UnicodeDecodeError:  # a command read from half-decoded text would be a guess
        raise ConfigError(f"{path}: is not UTF-8 text") from None


def _npm(root: Path) -> dict[str, str]:
    scripts = json.loads(_read(root / "package.json") or "{}").get("scripts", {})
    if not isinstance(scripts, dict):
        raise ValueError('"scripts" is not an object')
    return {name: f"npm run {name}" for name, body in scripts.items() if isinstance(body, str) and body.strip()}


def _python(root: Path) -> dict[str, str]:
    tool = tomllib.loads(_read(root / "pyproject.toml")).get("tool", {})
    if not isinstance(tool, dict):
        raise ValueError('"tool" is not a table')
    pytest, e2e = "pytest" in tool, (root / "tests/e2e").is_dir()
    return {"lint": "ruff check ." if "ruff" in tool else "", "test": "python3 -m pytest -q" if pytest else "",
            "e2e": "python3 -m pytest -q tests/e2e" if pytest and e2e else ""}


def _detect_commands(root: Path, names: list[str]) -> dict[str, str]:
    """names found in the Makefile, then package.json, then pyproject.toml.

    A later file is read only when a name is still unfound, so a broken one that is not needed is no error.
    """
    makefile = _read(root / "Makefile") if names else ""
    found = {name: f"make {name}" for name in names if re.search(rf"^{name}\s*:(?!=)", makefile, re.M)}
    for file, read in (("package.json", _npm), ("pyproject.toml", _python)):
        left = [name for name in names if name not in found]
        try:
            commands = read(root) if left else {}
        except (ValueError, AttributeError) as exc:
            raise ConfigError(f"{root / file}: cannot read it ({exc})") from None
        found.update({name: commands[name] for name in left if commands.get(name)})
    return found


def home() -> Path:
    return _path("CMEM_PUSH_HOME", "~/.cmem-push")


def channel() -> str:
    """CMEM_PUSH_CHANNEL, else the channel this code is installed under, else dev."""
    name = os.environ.get("CMEM_PUSH_CHANNEL")
    if not name:
        here, installed = Path(__file__).resolve(), (home() / "channels").resolve()
        name = here.relative_to(installed).parts[0] if here.is_relative_to(installed) else "dev"
    if name not in CHANNELS:
        raise ConfigError(f"unknown channel {name!r}: use one of {', '.join(CHANNELS)}")
    return name


def actor() -> str:
    """Who is running the command: CMEM_PUSH_ACTOR, GITHUB_ACTOR in CI, else the gh login."""
    return os.environ.get("CMEM_PUSH_ACTOR") or os.environ.get("GITHUB_ACTOR") or gh.current_user()


def _path(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable) or default).expanduser()


def devin_bin() -> str | None:
    """CMEM_PUSH_DEVIN (a path, or a name on the PATH), else devin on the PATH. None when there is none."""
    name = os.environ.get("CMEM_PUSH_DEVIN")
    if name and (os.sep in name or name.startswith("~")):
        return str(Path(name).expanduser())  # a path is returned as given: doctor says whether it runs
    return shutil.which(name or "devin")


def jev_launcher() -> Path:
    return _path("CMEM_PUSH_JEV", "~/.local/bin/jev-mcp")


def jury_module() -> Path:
    return _path("CMEM_PUSH_JURY_MODULE", "~/.local/lib/llmjury/provider_review_hook.py")


def jury_python() -> Path | None:
    """CMEM_PUSH_JURY_PYTHON, else the python beside the llmjury path in the jury's own config."""
    if os.environ.get("CMEM_PUSH_JURY_PYTHON"):
        return _path("CMEM_PUSH_JURY_PYTHON", "")
    try:
        llmjury = json.loads(Path("~/.config/llmjury/local-council.json").expanduser().read_text())["llmjury"]
        beside = Path(llmjury).expanduser()
        return beside.parent / "python" if beside.is_absolute() else None  # a bare name has no folder to look in
    except (OSError, ValueError, KeyError, TypeError):
        return None
