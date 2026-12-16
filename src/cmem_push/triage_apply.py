"""triage --apply: carry out a settled close or hold verdict on one PR. Nothing else is ever applied.

    what = triage_apply.close(repo, slug, row, facts, shapes)   # "closed #7"
    what = triage_apply.hold(slug, row, facts)                  # "held #7"

A close posts one comment, then closes. The comment cites the commit or PR that made this one
unnecessary and says how the author is credited, read from git and stated as it is. The branch is
never deleted. A hold adds the `hold` label, which keeps stage from merging the PR.
"""
from . import gh, gitio, records, triage_facts

MARK = "<!-- cmem-push:triage-close {} -->"  # in the comment, so a close that failed half way is not posted twice


def _people(repo, *log_args) -> list[tuple[str, str]]:
    """(who, name) per commit log_args names: its author, then its Co-authored-by lines. who is the email,
    or the name when there is none. Git may hold an empty author line: that author is listed as ("", "")."""
    out = gitio.git(repo, "log", "--format=author <%ae> %an%n%(trailers:key=Co-authored-by,valueonly,unfold)", *log_args)
    people = []
    for line in filter(None, map(str.strip, out.splitlines())):
        if line.startswith("author <"):
            email, _, name = line.removeprefix("author <").partition(">")
        else:
            name, _, email = line.rstrip(">").rpartition("<")
        people.append(((email.strip() or name.strip()).lower(), name.strip()))
    return people


def _named(people) -> set[str]:
    """Who these are, without the empty ones: two empty author lines are not the same person."""
    return {who for who, _ in people if who}


def credit(repo, row, mine, shapes) -> tuple[str, str, str]:
    """(what replaced the PR, how its author is credited, a short citation for the ledger)."""
    landed, base, other = row["landed"], mine["base"], shapes.get(row["overlaps"])
    if landed["there"] and landed["commit"]:
        commit = landed["commit"]
        people = _people(repo, "-1", commit)
        authors = _named(_people(repo, "--no-merges", f"{mine['fork']}..{mine['head']}"))
        subject = gitio.git(repo, "log", "-1", "--format=%s", commit)
        cited = f"commit {commit[:7]} ({subject}) on {base}"
        if people[0][0] in authors:
            how = "You are credited as the author of that commit."
        elif authors & _named(people[1:]):
            how = "You are credited as a co-author of that commit (Co-authored-by)."
        else:
            named = f"names {people[0][1]} as its author and" if people[0][1] else "has no author name and names"
            how = f"That commit {named} no author of this pull request as co-author. You are not credited in it."
        return f"Replaced by {cited}.", how, f"carried by commit {commit[:7]}"
    if landed["there"] and landed["how"] in ("ancestor", "cherry"):
        return (f"{base} already has every commit of this pull request.",
                f"Your own commits are on {base}, with you as their author.", f"its commits are on {base}")
    if landed["there"]:
        return (f"{base} already has this change: merging this pull request in changes nothing.",
                "No single commit could be matched to it, so no credit line can be shown here.",
                f"{base} already has the change")
    if row["overlaps"] and other:
        marks = [line[:1] for line in gitio.git(repo, "cherry", other["head"], mine["head"]).splitlines() if line]
        # git cherry lists nothing when every commit is in the other PR itself, so that is checked directly
        contained = set(marks) == {"-"} if marks else gitio.is_ancestor(repo, mine["head"], other["head"])
        authors = _named(_people(repo, "--no-merges", f"{mine['fork']}..{mine['head']}"))
        theirs = _named(_people(repo, "--no-merges", f"{other['fork']}..{other['head']}"))
        if contained and authors & theirs:
            how = f"Your commits are part of #{other['number']}, so they keep you as their author."
        elif contained:
            how = (f"#{other['number']} has the same changes as your commits, but under another author, "
                   "so you are not credited there as it stands.")
        elif authors & theirs:  # rewritten or squashed: no equal commit, but an author or Co-authored-by line is credit
            how = f"#{other['number']} does not contain your commits as they are, but it names you as an author or co-author."
        else:
            how = (f"#{other['number']} does not contain your commits and does not name you as an author or "
                   "co-author, so you are not credited there as it stands.")
        return f"Replaced by #{other['number']} ({other['title']}).", how, f"replaced by #{other['number']}"
    return ("No commit or pull request replaces it.", "Nothing of it was merged, so there is no credit to record.",
            "declined")


def close(repo, slug, row, facts, shapes) -> str:
    number, mark = int(row["pr"]), MARK.format(row["head"])
    replaced, how, cited = credit(repo, row, shapes[number], shapes)
    if not any(mark in comment["body"] for comment in facts["comments"]):
        gh.pr_comment(slug, number, "\n".join([
            f"**cmem-push triage: closing this as {row['verdict']}**", "", row["reason"], "", replaced, how, "",
            "The branch is left as it is. If this is wrong, reopen the pull request: it is not closed again "
            "unless new commits bring a new verdict.", mark]))
    gh.run(["pr", "close", str(number), "--repo", triage_facts.checked_slug(slug)])  # never --delete-branch
    records.add_pr_action(slug, number, row["head"], "closed", verdict=row["verdict"], note=cited)
    return f"closed #{number}"


def hold(slug, row, facts) -> str:
    number = int(row["pr"])
    if not facts["hold_label"]:
        gh.api(f"repos/{triage_facts.checked_slug(slug)}/issues/{number}/labels", "POST", {"labels[]": "hold"})
    records.add_pr_action(slug, number, row["head"], "held", verdict=row["verdict"], note=row["reason"])
    return f"held #{number}"
