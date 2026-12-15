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
DEFAULTS = {
    "base": "",
    "production": "main",
    "commands": {"lint": "", "test": "", "e2e": ""},
    "limits": {"diff_bytes": 35000, "files": 50},
    "review": {"threshold": 0.8, "max_rounds": 3, "author": "claude", "hosted": True, "trusted_reviewers": []},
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


def _merge(base: dict, over: dict, where: str) -> Config:
    out = Config()
    for key in [*base, *(k for k in over if k not in base)]:
        value = over.get(key, base.get(key))
        if isinstance(base.get(key), dict) and not isinstance(value, dict):
            raise ConfigError(f'{where}: "{key}" must be an object')
        if isinstance(value, dict):
            value = _merge(base.get(key, {}), over.get(key, {}), where)
        out[key] = value
    return out


def load(repo) -> Config:
    """The repo's config. Missing keys get defaults; base and commands are detected when not set."""
    root = gitio.root(repo)
    path, data = root / FILE, {}
    if path.exists():
        try:
            data = json.loads(path.read_text())
        except ValueError as exc:
            raise ConfigError(f"{path}: invalid JSON ({exc})") from None
        if not isinstance(data, dict):
            raise ConfigError(f"{path}: must be a JSON object")
    cfg = _merge(copy.deepcopy(DEFAULTS), data, str(path))
    cfg.repo = root
    cfg["base"] = cfg["base"] or _detect_base(root, cfg["production"])
    for name, command in _detect_commands(root).items():
        if name not in data.get("commands", {}):
            cfg["commands"][name] = command
    return cfg


def _detect_base(root: Path, production: str) -> str:
    if gitio.ref_exists(root, "origin/staging"):
        return "staging"
    head = gitio.run(root, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD").out.strip()
    return head.removeprefix("origin/") or production


def _read(path: Path) -> str:
    return path.read_text(errors="replace") if path.is_file() else ""


def _detect_commands(root: Path) -> dict[str, str]:
    """lint, test and e2e from the Makefile, then package.json, then pyproject.toml."""
    found, makefile = {}, _read(root / "Makefile")
    try:
        scripts = json.loads(_read(root / "package.json") or "{}").get("scripts", {})
        tool = tomllib.loads(_read(root / "pyproject.toml")).get("tool", {})
    except (ValueError, AttributeError) as exc:
        raise ConfigError(f"{root}: cannot read package.json or pyproject.toml ({exc})") from None
    python = {"lint": "ruff check ." if "ruff" in tool else "",
              "test": "python3 -m pytest -q" if "pytest" in tool else "",
              "e2e": "python3 -m pytest -q tests/e2e" if "pytest" in tool and (root / "tests/e2e").is_dir() else ""}
    for name in ("lint", "test", "e2e"):
        if re.search(rf"^{name}\s*:(?!=)", makefile, re.M):
            found[name] = f"make {name}"
        elif name in scripts:
            found[name] = f"npm run {name}"
        elif python[name]:
            found[name] = python[name]
    return found


def home() -> Path:
    return Path(os.environ.get("CMEM_PUSH_HOME") or Path.home() / ".cmem-push")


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
    return os.environ.get("CMEM_PUSH_DEVIN") or shutil.which("devin")


def jev_launcher() -> Path:
    return _path("CMEM_PUSH_JEV", "~/.local/bin/jev-mcp")


def jury_module() -> Path:
    return _path("CMEM_PUSH_JURY_MODULE", "~/.local/lib/llmjury/provider_review_hook.py")


def jury_python() -> Path | None:
    """CMEM_PUSH_JURY_PYTHON, else the python beside the llmjury path in the jury's own config."""
    if os.environ.get("CMEM_PUSH_JURY_PYTHON"):
        return _path("CMEM_PUSH_JURY_PYTHON", "")
    try:
        llmjury = json.loads(_path("", "~/.config/llmjury/local-council.json").read_text())["llmjury"]
        return Path(llmjury).expanduser().parent / "python"
    except (OSError, ValueError, KeyError, TypeError):
        return None
