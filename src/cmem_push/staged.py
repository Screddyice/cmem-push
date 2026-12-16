"""After the last merge of a stage run: the staging deploy, its smoke check and the repo's own
end-of-run check, on the tip of the base branch, and the cmem-push/staging status that says how it went."""
from . import decision, gh, gitio, incidents, proc, secrets, staging, steps, trial, workflows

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
    asked = decision.about_checks(sha, workflows.checks_of_code(slug, sha), gh.statuses(slug, sha))
    return decision.ask([asked])[0]["failing"]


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
        number = staging.pr_of(slug, began)
    except gh.GhError as failed:
        if failed.missing:
            raise
        number = None
    return {"tip": sha, "checks": failing, "commit": began, "pr": number,
            "subject": gitio.git(repo, "log", "-1", "--format=%s", began)}


def sequence(args, sha: str, todo) -> tuple[str, str, dict]:
    """Run the commands in a clean work tree of sha, stopping at the first that fails. Returns the state
    (success, failure or error), what went wrong, and what each command that ran printed, by its name."""
    ran = {}
    if not todo:
        return "success", "", ran
    with trial.worktree(args.repo, sha) as work:
        for name, command in todo:
            with steps.step(args, name) as step:
                done = proc.run(command, cwd=work, timeout=trial.TIMEOUT)
                ran[name] = done.out
                if trial.could_not(name, done):
                    step.block(trial.could_not(name, done))
                    return "error", f"{name} could not run: {trial.could_not(name, done)}", ran
                if not done.ok:
                    said = ((done.out + done.err).strip().splitlines() or [f"exit {done.code}"])[-1].strip()
                    if secrets.has_secret(said):  # this ends up in a commit status anyone can read
                        said = "its last line looks like it holds a secret, so it is not shown"
                    step.fail(said)
                    return "failure", f"{name} failed: {said}", ran
    return "success", "", ran


def finish(args, found: dict, trust) -> int:
    """Bring staging up to what landed and set cmem-push/staging on its tip. Returns the exit code this
    adds to the run. With nothing landed and a trusted success already on the tip there is nothing to do."""
    cfg, slug = args.config, args.slug
    sha = tip(args.repo, cfg.base)
    if found["incident"]:  # nothing is deployed on top of a landing that went wrong
        state, ran = "failure", []
        description = incidents.on_status(found["incident"]["number"], found["incident"]["reason"])
    else:
        seen = staging.status_on(slug, sha, staging.STAGING, trust)
        if not found["landed"] and seen["state"] == "success":
            return 0
        if seen["state"] is None and seen["ignored"]:
            found["warnings"].append(
                f"the {staging.STAGING} status on {cfg.base} is from {_listed(seen['ignored'])}, who is neither an "
                "admin nor a trusted reviewer, so the staging commands ran again. If that account is your CI, set "
                "stage.ci_account to it.")
        landed = f"{len(found['landed'])} landed" if found["landed"] else "nothing landed"
        state, wrong, ran = sequence(args, sha, commands(cfg))
        description = wrong or (f"{landed}; {_listed(list(ran))} passed" if ran else
                                f"{landed}; no staging deploy, smoke or end-of-run check is set")
    gh.set_status(slug, sha, staging.STAGING, state, description)
    found["staging"] = {"sha": sha, "state": state, "description": description, "ran": list(ran)}
    return EXIT[state]


def start_ci(args, found: dict) -> int:
    """Start CI on the base tip when it has no run there. GitHub starts no workflow for a merge made with
    a workflow's own token, and promote refuses a commit without checks. The tip is looked at also when
    nothing landed, so a start that failed is tried again. Returns the exit code this adds to the run."""
    cfg = args.config
    file, sha = cfg.stage.ci_workflow, gitio.head_sha(args.repo, f"origin/{cfg.base}")
    if found["incident"] or not (file or found["landed"]):
        return 0
    if not file:
        found["ci"] = {"workflow": file, "sha": sha, "state": "not checked", "why": "stage.ci_workflow is not set"}
        return 0
    with steps.step(args, "start CI") as step:
        try:
            started = workflows.start_ci(args.slug, file, cfg.base, sha)
        except gh.GhError as failed:
            step.block(str(failed))
            found["ci"] = {"workflow": file, "sha": sha, "state": "failed", "why": str(failed)}
            return EXIT["error"]
    if started or found["landed"]:
        found["ci"] = {"workflow": file, "sha": sha, "state": "started" if started else "has a run", "why": ""}
    return 0
