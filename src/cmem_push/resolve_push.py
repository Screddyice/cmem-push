"""resolve --push: put a verified result where the PR can use it, and say so in one comment.

    resolve_push.deliver(repo, slug, cfg, pr, row, job)   # fills row["pushed"], row["state"], returns what changed
    resolve_push.give_up(slug, row)                        # a PR that could not be finished: one comment, recorded blocked

New commits go on top of the author's on the PR's own branch: never a force-push, never the base or
production branch. When the author pushed meanwhile, their commits are merged in and the result is
checked again; when theirs already does the work, ours is dropped. When maintainers may not edit the
branch, the result goes to our own branch, which carries the author's commits unchanged, and the
comment says exactly what was changed.
"""
from . import CmemError, gh, gitio, records, resolve_loop, triage_facts, triage_landed

OWN = "cmem-push/pr-{}"


def _bullets(row, base) -> list[str]:
    """One to three bullets: what was changed and why."""
    said, work = [], {part["kind"]: part for part in row["work"]}
    if "merge" in work:
        cause = next((line.partition(":")[2].strip() for line in work["merge"]["diagnosis"].splitlines()
                      if line.upper().startswith("CAUSE:")), "")
        said.append(f"Merged `{base}` in and resolved the conflict in {', '.join(work['merge']['conflicts'])}."
                    + (f" Cause: {cause}" if cause else ""))
    if row["restored"]:
        said.append(f"Put {', '.join(row['restored'])} back to the version on `{base}`: built output does not land "
                    "from a pull request, its source does.")
    if row["gaps"]:
        said.append("Finished what was left: " + "; ".join(row["gaps"][:3])
                    + (f" (and {len(row['gaps']) - 3} more)" if len(row["gaps"]) > 3 else ""))
    return [f"- {' '.join(line.split())}" for line in said] or [f"- Merged `{base}` in."]


def _fork(repo, slug, pr) -> str:
    """Where the PR's branch lives: origin, or the contributor's fork at the same host."""
    if not pr.get("isCrossRepository"):
        return "origin"
    owner = (pr.get("headRepositoryOwner") or {}).get("login") or ""
    name = (pr.get("headRepository") or {}).get("name") or slug.partition("/")[2]
    # the address as configured: `git remote get-url` would give it after the person's own url rewrites
    there, url = triage_facts.checked_slug(f"{owner}/{name}"), gitio.git(repo, "config", "--get", "remote.origin.url")
    if slug not in url:
        raise gitio.GitError(f"cannot work out the fork's address from origin ({url}) for {there}")
    return url.replace(slug, there)


def _send(tree, sha, remote, branch) -> None:
    gitio.push(tree.path, f"{sha}:refs/heads/{branch}", remote)  # a fast-forward or nothing: gitio never forces


def deliver(repo, slug, cfg, pr, row, job) -> str:
    number, tree, branch, base = row["pr"], job.tree, row["branch"], pr["baseRefName"]
    said = "\n".join(_bullets(row, base))
    if pr.get("isCrossRepository") and not pr.get("maintainerCanModify"):
        own = OWN.format(number)
        try:
            _send(tree, row["new_head"], "origin", own)
        except gitio.GitError:  # an older result is there: keep it, and put this one beside it
            own = f"{own}-{row['new_head'][:7]}"
            _send(tree, row["new_head"], "origin", own)
        gh.pr_comment(slug, number, "\n".join([
            "**cmem-push resolve: this pull request needs these changes before it can land**", "", said, "",
            f"They are done on the branch `{own}` of this repository, on top of your commits, which are unchanged "
            "there. It could not be pushed to your branch because maintainers may not edit it. Merge that branch "
            "into yours, or allow edits from maintainers and this will be pushed for you."]))
        records.add_pr_action(slug, number, row["head"], "blocked", note=f"finished on {own}; the author has to take it")
        row.update(state="handed", pushed=own)
        return f"pushed {len(row['commits'])} commit(s) to {own} for #{number}"
    if not pr.get("isCrossRepository") and branch in (cfg["base"], cfg["production"], base):
        raise CmemError(f"PR #{number} comes from {branch}, a base or production branch: resolve never pushes there")
    remote = _fork(repo, slug, pr)
    try:
        _send(tree, row["new_head"], remote, branch)
    except gitio.GitError as refused:
        theirs = gh.pr_view(slug, number, "headRefOid")["headRefOid"]
        if theirs == row["head"]:
            raise
        row["notes"].append(f"the author pushed meanwhile ({theirs[:7]}): their commits were merged in, not overwritten")
        triage_landed.fetch_head(repo, number, theirs)
        merged = gitio.run(tree.path, "merge", "--no-ff", "--no-edit", "-q", theirs)
        if not merged.ok:
            conflict = merged.code == 1 and gitio.ref_exists(tree.path, "MERGE_HEAD")
            gitio.run(tree.path, "merge", "--abort")
            if not conflict:
                raise gitio.GitError(f"PR #{number}: git could not merge in what the author pushed meanwhile "
                                     f"({theirs[:7]}): {(merged.err or merged.out).strip()}") from refused
            raise CmemError(f"PR #{number}: the author pushed {theirs[:7]} meanwhile and it conflicts with this "
                            "result; the next run starts from their head") from refused
        if not gitio.diff_names(tree.path, theirs, "HEAD"):
            row.update(state="nothing", new_head=None, reason="the author's own push already does it; our work was dropped")
            return ""
        failures = resolve_loop.recheck(job)
        if failures:
            row.update(state="blocked", failures=failures, reason="after merging the author's new commits: " + "; ".join(failures))
            return ""
        row["new_head"] = gitio.head_sha(tree.path)
        _send(tree, row["new_head"], remote, branch)
    gh.pr_comment(slug, number, "\n".join([
        "**cmem-push resolve: finished on this branch**", "", said, "",
        "Your commits are unchanged; these were added on top of them. The new head needs CI and a new review."]))
    records.add_pr_action(slug, number, row["new_head"], "finished", note=f"pushed {len(row['commits'])} commit(s)")
    row["pushed"] = branch
    return f"pushed {len(row['commits'])} commit(s) to {branch} for #{number}"


def give_up(slug, row) -> str:
    """A PR resolve could not finish: the diagnosis goes in one comment and the PR is recorded blocked."""
    gh.pr_comment(slug, row["pr"], "\n".join([
        f"**cmem-push resolve: could not finish this in {row['attempts']} attempt(s)**", "",
        "Diagnosis:", row["diagnosis"] or "(none)", "", "What the last attempt failed:",
        *[f"- {failure}" for failure in row["failures"]], "",
        "Nothing was pushed. It is left alone until there is a new commit."]))
    records.add_pr_action(slug, row["pr"], row["head"], "blocked", note="resolve could not finish it: " + row["reason"])
    return f"commented on #{row['pr']}"
