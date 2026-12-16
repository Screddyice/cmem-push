"""init: set a repo up for cmem-push with a detected .cmem-push.json, or a recipe's, and the workflow files.

It writes into the work tree and nothing else: it never overwrites a file, never commits and never
creates a branch. What it wrote is for a person to read and send through a pull request.
"""
import json
import re
from pathlib import Path

from .. import CmemError, assets, cli, config, gitio, recipes, steps

WORKFLOWS = Path(".github") / "workflows"
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+")  # owner/name, and nothing YAML could read otherwise
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]*")
THERE = "it was already there"
CI_ACCOUNT = "github-actions[bot]"  # who the workflows set statuses as with GitHub's own token (stage.ci_account)


def register(subparsers):
    parser = subparsers.add_parser("init", help="write a detected .cmem-push.json and the workflow files")
    parser.add_argument("--branches", action="store_true",
                        help="say which branch model the repo is in and how to add staging; writes nothing")
    parser.add_argument("--recipe", default="", metavar="NAME",
                        help="start from the ready config in recipes/NAME instead of a detected one")
    parser.add_argument("--no-workflows", action="store_true", help="write the config file only")
    parser.add_argument("--tool-repo", default="", metavar="OWNER/NAME",
                        help="the GitHub repo the workflows fetch cmem-push from (default: where this code came from)")
    parser.add_argument("--tool-ref", default="", metavar="REF",
                        help="the branch or tag of it to run (default: its production branch)")
    parser.set_defaults(func=run)


def _usage(message: str) -> CmemError:
    return CmemError(message, exit_code=2)


def _production(args) -> str:
    """The production branch: what the repo's file says, else the remote's default branch, else the default."""
    if (args.repo / config.FILE).exists():
        return args.config.production
    asked = gitio.run(args.repo, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    found = asked.out.strip().removeprefix("origin/")
    return found if asked.ok and REF.fullmatch(found) else args.config.production


def _branches(args) -> dict:
    base, production = args.config.base, _production(args)
    one = base == production
    return {"model": "one" if one else "two", "base": base, "production": production,
            "add_staging": f"git push origin origin/{production}:refs/heads/staging" if one else None}


def _said(branches: dict) -> str:
    if branches["model"] == "two":
        return (f"two branches: pull requests land on {branches['base']}, and promote moves it to "
                f"{branches['production']}")
    return (f"one branch: {branches['production']} is the base and production, so a pull request's head plays the "
            f"part of staging. To add a staging branch, an admin runs: {branches['add_staging']}")


def _tool(args) -> dict:
    """The repo and ref the copied workflows fetch this tool from. Both end up inside a YAML file."""
    repo, ref = args.tool_repo, args.tool_ref
    if not (repo and ref):
        try:
            tool = assets.checkout()
            repo = repo or gitio.parse_slug(gitio.run(tool, "config", "--get", "remote.origin.url").out) or ""
            ref = ref or config.load(tool).production
        except CmemError as exc:
            if exc.exit_code != 2:  # git itself failed: blocked, not "unknown"
                raise
    if not (repo and ref):
        raise _usage("cannot tell which GitHub repo the workflows should fetch cmem-push from: pass "
                     "--tool-repo OWNER/NAME and --tool-ref REF, or --no-workflows to write the config alone")
    if not SLUG.fullmatch(repo):
        raise _usage(f"--tool-repo {repo!r}: expected OWNER/NAME")
    if not REF.fullmatch(ref):
        raise _usage(f"--tool-ref {ref!r}: expected a branch or tag name")
    return {"repo": repo, "ref": ref}


def _detected(args, production: str) -> tuple[dict, list[str]]:
    """What goes in the file, and the commands that were looked for and not found.

    The base is left out so it stays detected: it becomes staging the day origin/staging exists. A
    command that was not found is left out too, because an empty one in the file means "this repo
    has none" and would stop it being detected later.
    """
    found = {name: args.config.commands[name] for name in config.DETECTED if args.config.commands[name]}
    return ({"production": production, **({"commands": found} if found else {})},
            [name for name in config.DETECTED if name not in found])


def _recipe(args) -> tuple[str, dict]:
    """The text of the recipe's config, to be copied as it is. It never replaces a config that differs."""
    recipe, there = recipes.get(args.recipe), args.repo / config.FILE
    try:
        text = recipe.config.read_text(encoding="utf-8")
        settings = json.loads(text)
    except (OSError, ValueError) as exc:
        raise CmemError(f"the recipe {recipe.name} is broken: cannot read {recipe.config} ({exc})") from None
    if (there.is_symlink() or there.exists()) and (not there.is_file() or there.read_text(encoding="utf-8") != text):
        raise _usage(f"this repo already has a {config.FILE}, so the {recipe.name} recipe was not applied and nothing "
                     f"was written. A recipe is a starting point: compare the file with {recipe.config}, or move it "
                     "away and run init again.")
    return text, settings


def _accepted(args, recipe: str) -> None:
    """The recipe's config is now the repo's: load it as every command will. One this version refuses is removed."""
    try:
        config.load(args.repo)
    except CmemError as exc:
        (args.repo / config.FILE).unlink()
        raise CmemError(f"the recipe {recipe} is not a config this version accepts, so it was not left in the repo: "
                        f"{exc}") from None


def _write(repo: Path, name: Path, text: str) -> bool:
    """Create the file. False when something is already at that path, which is then left as it is."""
    path = repo / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8") as out:  # "x" never opens what is there: a file, a folder, a link
            out.write(text)
    except FileExistsError:
        if path.is_symlink() or path.exists():
            return False
        raise CmemError(f"cannot write {path}: {path.parent} is not a folder. Nothing there was changed.") from None
    except OSError as exc:
        raise CmemError(f"cannot write {path}: {exc.strerror}") from None
    return True


def run(args) -> int:
    with steps.step(args, "detect"):
        branches = _branches(args)
        if args.branches:
            cli.emit(args, {"branches": branches}, _said(branches))
            return 0
        if args.recipe:
            (text, settings), not_found, fitting = _recipe(args), [], []
        else:
            settings, not_found = _detected(args, branches["production"])
            if not args.no_workflows:  # their staging, preflight and size statuses count; a review from them never
                settings["stage"] = {"ci_account": CI_ACCOUNT}
            text, fitting = json.dumps(settings, indent=2) + "\n", recipes.matching(args.repo, args.slug)
        files = {Path(config.FILE): text}
        tool = None
        if not args.no_workflows:
            templates = sorted((assets.folder("templates") / "workflows").glob("*.yml"))
            if not templates:
                raise CmemError(f"this copy of cmem-push has no workflow templates in {assets.folder('templates')}")
            missing = [path for path in templates if not ((args.repo / WORKFLOWS / path.name).is_symlink()
                                                          or (args.repo / WORKFLOWS / path.name).exists())]
            tool = _tool(args) if missing else None  # every question is settled before the first file is written
            for path in templates:
                text = path.read_text(encoding="utf-8")
                files[WORKFLOWS / path.name] = (text.replace("__CMEM_PUSH_REPO__", tool["repo"])
                                                .replace("__CMEM_PUSH_REF__", tool["ref"]) if tool else text)
    written, kept = [], []
    with steps.step(args, "write"):
        for name, text in files.items():
            (written if _write(args.repo, name, text) else kept).append(name.as_posix())
            if args.recipe and written == [config.FILE]:
                _accepted(args, args.recipe)  # before any workflow file, so a refused recipe leaves nothing behind
    wrote_config = config.FILE in written
    lines = [f"wrote {name}" for name in written] + [f"kept {name}: {THERE}" for name in kept]
    if wrote_config and not_found:
        lines.append(f"not found: {', '.join(not_found)} (add them under commands in {config.FILE} if the repo "
                     "has them)")
    if args.recipe and wrote_config:
        lines.append(f"started from the {args.recipe} recipe: {recipes.get(args.recipe).folder / 'README.md'} says "
                     "what it assumes")
    lines += [f"the {recipe.name} recipe fits this repo ({recipe.about}). To start from it instead, move "
              f"{config.FILE} away and run: cmem-push init --recipe {recipe.name}" for recipe in fitting]
    lines.append(_said(branches))
    if written:
        lines.append("Read what was written, then send it through a pull request (cmem-push pr).")
    if any(name != config.FILE for name in written):  # scheduled workflows run from the default branch only
        lines.append(f"The two schedules start once the workflow files reach {branches['production']}.")
        lines.append("If a GitHub Actions workflow is this repo's CI, give it a workflow_dispatch trigger and set "
                     f"stage.ci_workflow in {config.FILE} to its file name: GitHub starts no CI for a merge made with "
                     "a workflow's own token.")
    args.detail.update(written=len(written), kept=len(kept))
    cli.emit(args, {"written": written, "kept": [{"path": name, "why": THERE} for name in kept],
                    "config": settings if wrote_config else None, "not_found": not_found, "tool": tool,
                    "recipe": args.recipe or None,
                    "recipes": [{"name": recipe.name, "about": recipe.about} for recipe in fitting],
                    "branches": branches}, "\n".join(lines))
    return 0
