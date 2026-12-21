"""Settings: .cmem-push.json merged over detected defaults, and the environment overrides."""
import copy
import json
import math
import os
import re
import shutil
import tomllib
from datetime import datetime
from pathlib import Path

from . import CmemError, calibration, gh, gitio, workflows

FILE = ".cmem-push.json"
CHANNELS = ("dev", "staging", "production")
# A branch name as git accepts it: no leading dash, no revision syntax (.. ~ ^ : @{), no glob or space.
_BRANCH = re.compile(r"^(?!-)(?!.*(?:\.\.|@\{|//))[^\s~^:?*\[\\]+(?<![./])$")

DEFAULTS = {
    "base": "",
    "production": "main",
    "commands": {"lint": "", "test": "", "e2e": "", "typecheck": "", "baseline": False, "failures": "", "proof": "",
                 "test_split": ""},  # prints the files of one part: {part} of {parts}
    "limits": {"diff_bytes": 35000, "files": 50, "exclude": [], "piece_bytes": 28000},
    "review": {"threshold": 0.8, "max_rounds": 3, "author": "claude", "hosted": True, "trusted_reviewers": [],
               "reviewers": {},  # reviewer name -> what it is good at; empty keeps the review command's own
               "context_files": [], "context_chars": 40000,
               "max_heads": 4,  # heads of one PR that get a review before the PR is parked
               "max_silent_runs": 3,  # runs in a row nobody answered on one head before the PR is parked
               "lesson_projects": [],  # claude-mem projects searched for lessons; unset is this repo's own name
               "lanes": 4,  # pieces of one big diff reviewed and proven at the same time
               "calibration": []},  # [raw score, probability] points; empty compares the raw score
    "database": {"engine": "sqlite", "migrations": "migrations", "seed": "", "data_checks": [],
                 "staging_url_env": "STAGING_DATABASE_URL", "production_url_env": "PRODUCTION_DATABASE_URL",
                 "rehearse": {"setup": "", "open": "", "seed": ""}, "snapshot": "",
                 "version": {"file": "", "pattern": ""}, "watch": []},
    "deploy": {"staging": "", "production": "", "smoke": {"staging": "", "production": ""}},
    "merge": {"method": "merge", "subject": ""},
    "split": {"pairs": []},
    "gates": {"readme": True, "patterns": []},
    "paths": {"generated": [], "forbidden": [], "protected": [], "flagged": []},
    "gate": {"after_stage": ""},
    "triage": {"verdicts": {}, "protected_verdict": "HOLD", "import": ""},
    "resolve": {"host": "claude", "max_attempts": 2},
    "promote": {"tag": "prod-%Y%m%d-%H%M%S", "after": "",
                "overlap_ignore": ["README.md"],  # every PR updates it, so two that did meet nowhere
                "hold_on": "any"},  # which confirmed findings of the combined review hold a release
    "stage": {"retarget": True, "ci_account": "",  # the account CI runs as: trusted for what CI sets only
              "ci_workflow": "",  # the file name of the CI workflow stage starts on a landing that got no CI run
              "test_parts": 1},  # trial merge runs the test command in this many parts at once; 1 is the whole suite
    "policy": {"min_cases": 16, "false_alarm_weight": 1.0, "seconds_weight": 0.1, "max_unsafe_pass": 0.1,
               "max_clean_blocked": 0.25, "max_error_rate": 0.3},
    "bench": {"escape_days": 7},
}
HOLD_ON = ("any", "serious")
DETECTED = ("lint", "test", "e2e")  # the commands looked for in the repo when the file does not set them
ENGINES = ("sqlite", "postgres", "app")
NEXT = ("land", "finish", "close", "hold", "block")  # what a triage verdict leads to
DEFAULT_VERDICTS = {  # used when the repo names no verdicts of its own; a recipe replaces the whole list
    "MERGE": {"means": "Correct, tested and ready to land as it is.", "next": "land"},
    "REWORK": {"means": "Partly right and worth finishing on its own branch.", "next": "finish"},
    "SUPERSEDED": {"means": "Already on the base branch, or covered by another pull request.", "next": "close"},
    "DECLINE": {"means": "Not a change this repo should take.", "next": "close"},
    "HOLD": {"means": "Needs a decision from a person before anything else happens.", "next": "hold"},
}
# Lists whose items are objects: key -> (fields every item needs, fields it may leave out and their default).
ITEMS = {
    "paths.generated": ({"glob": str}, {}),
    "paths.forbidden": ({"glob": str, "why": str}, {}),
    "paths.protected": ({"glob": str, "why": str, "owners": list}, {}),
    "paths.flagged": ({"glob": str, "why": str}, {}),
    "gates.patterns": ({"name": str, "pattern": str}, {"paths": []}),
    "split.pairs": ({"source": str, "tests": str}, {}),
}
_FREE_LISTS = ("review.calibration",)  # lists checked on their own in load(), not as names
_PLAIN_GLOB = ("paths.generated", "paths.forbidden")  # an entry of these may also be a plain glob string
_AT_LEAST_ONE = ("review.max_rounds", "review.max_heads", "review.max_silent_runs", "review.lanes", "limits.diff_bytes",
                 "limits.files", "limits.piece_bytes", "resolve.max_attempts", "policy.min_cases",
                 "bench.escape_days", "stage.test_parts")  # zero would switch each off
_SHARES = ("policy.max_unsafe_pass", "policy.max_clean_blocked", "policy.max_error_rate")
_WEIGHTS = ("policy.false_alarm_weight", "policy.seconds_weight")


class ConfigError(CmemError):
    def __init__(self, message: str):
        super().__init__(message, exit_code=2)


class Config(dict):
    """A dict whose keys also read as attributes (cfg.review.threshold). cfg.repo is the repo root and
    cfg.own_verdicts says whether the file names its own triage.verdicts (False: the defaults are in use)."""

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
        if key in base and isinstance(default, list) and f"{prefix}{key}" not in ITEMS \
                and f"{prefix}{key}" not in _FREE_LISTS and not _names(value):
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
    wrong = calibration.check(cfg["review"]["calibration"])
    if wrong:
        raise ConfigError(f'{path}: "review.calibration" {wrong}')
    _check(cfg, root, lambda key, rule: ConfigError(f'{path}: "{key}" {rule}'))
    if "lesson_projects" not in data.get("review", {}):  # [] written on purpose means claude-mem is not asked
        slug = gitio.parse_slug(gitio.origin_url(root))
        cfg["review"]["lesson_projects"] = [slug.split("/")[1]] if slug else []
    cfg.own_verdicts = bool(cfg["triage"]["verdicts"])
    _check_triage(cfg["triage"], lambda key, rule: ConfigError(f'{path}: "{key}" {rule}'))
    if not cfg["base"]:
        cfg["base"] = _detect_base(root, cfg["production"])
        if not _is_branch(root, cfg["base"]):  # the remote chose this name; it becomes a git argument too
            raise ConfigError(f'{root}: the default branch "{cfg["base"]}" is not a usable branch name; '
                              f'set "base" in {FILE}')
    given = data.get("commands", {})
    for name, command in cfg["commands"].items():
        if name in ("baseline", "failures"):  # a yes/no setting and a pattern: neither is a command line to trim
            continue
        if not isinstance(command, str):  # a command the defaults do not name is still a command line
            raise ConfigError(f'{path}: "commands.{name}" must be a string')
        cfg["commands"][name] = command.strip()
    # "" written on purpose means "no such command here". Only spaces is a slip: detect, as for a missing key.
    unset = [name for name in DETECTED if name not in given or (given[name] and not given[name].strip())]
    cfg["commands"].update(_detect_commands(root, unset))
    return cfg


def _names(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)


def _regex(text: str, key: str, bad, empty_ok=False) -> re.Pattern:
    try:
        found = re.compile(text)
    except re.error as exc:
        raise bad(key, f"is not a regular expression ({exc})") from None
    if not empty_ok and found.search(""):  # it would match every line there is
        raise bad(key, "must not match an empty line")
    return found


def _check(cfg: Config, root: Path, bad) -> None:
    """The rules a type alone cannot say. bad(key, rule) builds the error that names the file and the key."""
    def value(key):
        section, name = key.split(".")
        return cfg[section][name]

    for key in _AT_LEAST_ONE:
        if value(key) < 1:
            raise bad(key, "must be 1 or more")
    for key in _SHARES:
        if not 0 <= value(key) <= 1:  # also stops NaN and Infinity
            raise bad(key, "must be between 0 and 1")
    for key in _WEIGHTS + ("review.context_chars",):
        if not (math.isfinite(value(key)) and value(key) >= 0):
            raise bad(key, "must be 0 or more")
    for key, allowed in (("merge.method", gh.MERGE_METHODS), ("database.engine", ENGINES),
                         ("promote.hold_on", HOLD_ON)):
        if value(key) not in allowed:
            raise bad(key, f"must be one of {', '.join(allowed)}")
    for key, (needed, optional) in ITEMS.items():
        section, name = key.split(".")
        cfg[section][name] = [_item(item, f"{key}[{at}]", needed, optional, bad, key in _PLAIN_GLOB)
                              for at, item in enumerate(value(key))]
    for at, entry in enumerate(cfg["gates"]["patterns"]):
        _regex(entry["pattern"], f"gates.patterns[{at}].pattern", bad)
    commands, database = cfg["commands"], cfg["database"]
    if not commands["failures"].strip():  # only spaces is not a pattern
        commands["failures"] = ""
    if commands["failures"]:
        _regex(commands["failures"], "commands.failures", bad)
    elif commands["baseline"]:  # nothing could tell which tests failed on the base
        raise bad("commands.failures", 'must be set when "commands.baseline" is true')
    if commands["proof"].strip() and "{files}" not in commands["proof"]:
        raise bad("commands.proof", "must hold {files}, where the test files go")
    if cfg["stage"]["test_parts"] > 1 and ("{part}" not in commands["test_split"]
                                           or "{parts}" not in commands["test_split"]):
        raise bad("commands.test_split",
                  'must hold {part} and {parts} when "stage.test_parts" is more than 1')
    if database["engine"] == "app" and not database["rehearse"]["open"].strip():
        raise bad("database.rehearse.open", 'must be set when "database.engine" is app')
    version = database["version"]
    if bool(version["file"]) != bool(version["pattern"]):
        raise bad("database.version", 'needs both "file" and "pattern"')
    if version["pattern"] and _regex(version["pattern"], "database.version.pattern", bad, empty_ok=True).groups != 1:
        raise bad("database.version.pattern", "must have one group, around the number")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", cfg["resolve"]["host"]):  # it becomes a command argument
        raise bad("resolve.host", "must be a plain name")
    file = cfg["stage"]["ci_workflow"]  # it becomes part of an API path, and our own runs are never CI
    if file and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.ya?ml", file) or file in workflows.OWN):
        raise bad("stage.ci_workflow", "must be the file name of the repo's CI workflow, such as ci.yml")
    for glob in cfg["promote"]["overlap_ignore"]:  # what is left once the root markers are gone must name a file
        if not [name for name in glob.split("/") if name not in ("", ".")]:
            raise bad("promote.overlap_ignore", f"{glob!r} is not a glob that names a file")
    tag = cfg["promote"]["tag"]
    if tag:  # empty means no tag; anything else becomes a git argument
        try:
            made = datetime(2026, 1, 2, 3, 4, 5).strftime(tag)
        except ValueError:
            made = ""
        if not _is_branch(root, made) or not _git_takes(root, "tag", f"refs/tags/{made}"):
            raise bad("promote.tag", "must give a tag name git accepts")


def _item(item, where: str, needed: dict, optional: dict, bad, plain: bool = False):
    """One object in a list such as paths.forbidden: every needed field there, a string or a list of names.
    With plain, the entry may be a glob string instead, and is kept as one."""
    if plain and isinstance(item, str):
        if not item.strip():
            raise bad(where, "must not be empty")
        return item
    if not isinstance(item, dict):
        raise bad(where, "must be a glob or an object" if plain else "must be an object")
    item = Config({**copy.deepcopy(optional), **item})
    for field, kind in [*needed.items(), *((name, type(default)) for name, default in optional.items())]:
        if not isinstance(item.get(field), kind):
            raise bad(f"{where}.{field}", f"must be {_kind(kind())}")
        if kind is str and not item[field].strip():
            raise bad(f"{where}.{field}", "must not be empty")
        if kind is list and not _names(item[field]):
            raise bad(f"{where}.{field}", "must be a list of names")
    return item


def _check_triage(triage: Config, bad) -> None:
    """Every verdict says what it means and what comes next. With none named, the five defaults apply."""
    if not triage["verdicts"]:
        triage["verdicts"] = Config({name: Config(verdict) for name, verdict in DEFAULT_VERDICTS.items()})
    for name, verdict in triage["verdicts"].items():
        key = f"triage.verdicts.{name}"
        if not isinstance(verdict, dict):
            raise bad(key, 'must be an object with "means" and "next"')
        if not isinstance(verdict.get("means"), str) or not verdict["means"].strip():
            raise bad(f"{key}.means", "must be a string that says what the verdict means")
        if verdict.get("next") not in NEXT:
            raise bad(f"{key}.next", f"must be one of {', '.join(NEXT)}")
    if triage["protected_verdict"] not in triage["verdicts"]:
        raise bad("triage.protected_verdict", f"must be one of {', '.join(triage['verdicts'])}")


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
    return _git_takes(root, "branch", f"refs/heads/{name}")  # .lock, a leading dot, a control char


def _git_takes(root: Path, kind: str, ref: str) -> bool:
    asked = gitio.run(root, "check-ref-format", ref)
    if asked.code not in (0, 1):  # git could not answer: that is a blocked run, not a bad name
        name = ref.split("/", 2)[2]
        raise gitio.GitError(f"{root}: cannot check the {kind} name {name!r}: {asked.err.strip() or asked.code}")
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
