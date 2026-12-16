"""After the last merge of a stage run: the staging deploy, its smoke check and the repo's own
end-of-run check, on the tip of the base branch, and the cmem-push/staging status that says how it went."""
from . import gh, gitio, incidents, proc, staging, steps, trial

EXIT = {"success": 0, "failure": 1, "error": 3}
DEPTH = 10  # how many commits back a red streak is traced


def commands(cfg) -> list[tuple[str, str]]:
    """The commands that are set, by their config key, in the order they run."""
    named = (("deploy.staging", cfg.deploy.staging), ("deploy.smoke.staging", cfg.deploy.smoke.staging),
             ("gate.after_stage", cfg.gate.after_stage))
    return [(name, command) for name, command in named if command.strip()]


def _listed(names) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def tip(repo, base: str) -> str:
    gitio.fetch(repo, "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}")
    return gitio.head_sha(repo, f"origin/{base}")


def _failing(slug, sha: str) -> list[str]:
    return staging.checks(gh.check_runs(slug, sha), gh.statuses(slug, sha))["failing"]


def red(repo, slug, sha: str):
    """None while no check on the base tip is failing. Otherwise what is failing and the commit the
    red streak began with, traced back along the branch, with the PR GitHub says it came from."""
    failing = _failing(slug, sha)
    if not failing:
        return None
    began = sha
    for older in gitio.git(repo, "rev-list", "--first-parent", "-n", str(DEPTH + 1), sha).split()[1:]:
        if not _failing(slug, older):
            break
        began = older
    try:
        prs = gh.api(f"repos/{gh._repo(slug)}/commits/{began}/pulls")
        number = prs[0]["number"] if prs else None
    except (gh.GhError, KeyError, TypeError, IndexError) as failed:
        if getattr(failed, "missing", False):
            raise
        number = None
    return {"tip": sha, "checks": failing, "commit": began, "pr": number,
            "subject": gitio.git(repo, "log", "-1", "--format=%s", began)}


def _run(args, sha: str, todo, landed: str) -> tuple[str, str, list[str]]:
    """Run the commands in a clean work tree of sha, stopping at the first that fails.
    Returns (state, description, the names that ran)."""
    ran = []
    if not todo:
        return "success", f"{landed}; no staging deploy, smoke or end-of-run check is set", ran
    with trial.worktree(args.repo, sha) as work:
        for name, command in todo:
            ran.append(name)
            with steps.step(args, name) as step:
                done = proc.run(command, cwd=work, timeout=trial.TIMEOUT)
                if trial.could_not(name, done):
                    step.block(trial.could_not(name, done))
                    return "error", f"{name} could not run: {trial.could_not(name, done)}", ran
                if not done.ok:
                    said = ((done.out + done.err).strip().splitlines() or [f"exit {done.code}"])[-1].strip()
                    step.fail(said)
                    return "failure", f"{name} failed: {said}", ran
    return "success", f"{landed}; {_listed(ran)} passed", ran


def finish(args, found: dict, trust) -> int:
    """Bring staging up to what landed and set cmem-push/staging on its tip. Returns the exit code this
    adds to the run. With nothing landed and a trusted success already on the tip there is nothing to do."""
    cfg, slug = args.config, args.slug
    sha = tip(args.repo, cfg.base)
    if found["incident"]:  # nothing is deployed on top of a landing that went wrong
        state, ran = "failure", []
        description = incidents.on_status(found["incident"]["number"], found["incident"]["reason"])
    else:
        seen = staging.verdict(gh.statuses(slug, sha), staging.STAGING, trust)
        if not found["landed"] and seen["state"] == "success":
            return 0
        if seen["state"] is None and seen["ignored"]:
            found["warnings"].append(
                f"the {staging.STAGING} status on {cfg.base} is from {_listed(seen['ignored'])}, who is neither an "
                "admin nor a trusted reviewer, so the staging commands ran again. If that account is your CI, list "
                "it in review.trusted_reviewers.")
        landed = f"{len(found['landed'])} landed" if found["landed"] else "nothing landed"
        state, description, ran = _run(args, sha, commands(cfg), landed)
    gh.set_status(slug, sha, staging.STAGING, state, description)
    found["staging"] = {"sha": sha, "state": state, "description": description, "ran": ran}
    return EXIT[state]
