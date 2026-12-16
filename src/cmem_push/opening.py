"""Opening and updating the pull request for `pr`: its title, its description, the push.

    found = opening.commits(repo, base, head)
    text = opening.block(opening.what(found), opening.why(found), ran, proof, report)
    opening.publish(repo, slug, branch, sha, base, opening.title(found), text)

The description `pr` writes sits between two markers. On an update only that block is replaced, so
anything a person wrote around it stays. The push sends the exact commit that was checked and never
overwrites a branch.
"""
import re

from . import CmemError, gh, gitio, secrets

START, END = "<!-- cmem-push:pr -->", "<!-- /cmem-push:pr -->"
_SHOWN = 20  # how many names a list in the description holds before it says how many more there are


def commits(repo, base: str, head: str) -> list[dict]:
    """The commits from base to head, oldest first, each {"subject", "body"}."""
    log = gitio.git(repo, "log", "--reverse", "--format=%s%x1f%b%x1e", f"{base}..{head}")
    return [{"subject": subject.strip(), "body": body.strip()}
            for subject, _, body in (entry.strip().partition("\x1f") for entry in log.split("\x1e") if entry.strip())]


def title(found: list[dict], given: str = "") -> str:
    """given, else the subject of the oldest commit that has one. With neither, a usage error (exit 2): a pull
    request needs a title."""
    taken = given.strip() or next((commit["subject"] for commit in found if commit["subject"]), "")
    if not taken:
        raise CmemError("no --title was given and no commit on this branch has a message to take one from. "
                        "Give one with --title.", exit_code=2)
    return taken


def no_secret(found: list[dict], given: str = "") -> None:
    """Stop (exit 1) when a commit message or the title given holds what looks like a key or token. The
    diff gate reads files only, and a push publishes the messages with them. The text is never repeated."""
    if secrets.has_secret(given):
        raise CmemError("--title holds what looks like a key or token. Nothing was run, pushed or opened.", exit_code=1)
    for commit in found:
        if secrets.has_secret(f"{commit['subject']}\n{commit['body']}"):
            shown = "a commit" if secrets.has_secret(commit["subject"]) else f"the commit \"{commit['subject']}\""
            raise CmemError(f"the commit message of {shown} holds what looks like a key or token. Reword it and rotate "
                            "the key. Nothing was run, pushed or opened.", exit_code=1)


def what(found: list[dict], given: str = "") -> str:
    return given.strip() or "\n".join(f"- {commit['subject']}" for commit in found[:_SHOWN])


def why(found: list[dict], given: str = "") -> str:
    bodies = [commit["body"] for commit in found if commit["body"]]
    return given.strip() or (bodies[0] if bodies else "_Not given. Say why with `--why`, or in the first commit's message._")


def _safe(text: str) -> str:
    """Text for the description. Nothing that looks like a key or token is ever published."""
    return "_(withheld: it holds what looks like a key or token)_" if secrets.has_secret(text) else text.strip()


def _output(ran) -> list[str]:
    tail = ran.tail()
    if not tail.strip():
        return []
    if secrets.has_secret(tail):
        return ["", "  _(output withheld: it holds what looks like a key or token)_", ""]
    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", tail)), default=0))
    return ["", fence, tail, fence, ""]


def _names(names) -> str:
    names = list(names)
    return ", ".join(names[:_SHOWN]) + (f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else "")


def _tested(ran, proof, baseline) -> list[str]:
    lines = []
    for one in ran:
        if one.outcome == "skipped":
            lines.append(f"- {one.name}: {one.why}")
            continue
        ended = {"ok": "passed", "failed": "failed", "blocked": "could not run"}[one.outcome]
        lines.append(f"- {one.name}: `{_safe(one.command)}` {ended} in {one.seconds:.1f}s" + (f" ({one.why})" if one.why else ""))
        lines += _output(one)
    if proof and proof.status == "waived":
        lines.append(f"- No test proves this change: {_safe(proof.why)}")
    elif proof and proof.status == "not_needed":
        lines.append(f"- Red-first proof not needed: {proof.why}.")
    elif proof:
        lines.append(f"- Red-first proof ({_names(proof.tests)}): {proof.why}.")
        lines += _output(proof.ran) if proof.ran else []
    for key, said in (("known", "also fail on the base and do not count against this change"),
                      ("passed_again", "failed once and passed when run again")):
        if (baseline or {}).get(key):
            lines.append(f"- These tests {said}: {_names(baseline[key])}")
    return lines or ["- Nothing was run: no command is set."]


def _checks(report) -> list[str]:
    if report is None:
        return ["- The diff gates were not run."]
    lines = [f"- Size: {report.sections['size']}"] if report.sections.get("size") else []
    lines.append("- Diff gates: passed." if report.passed else "- Diff gates: failed.")
    lines += [f"- Failed: {item}" for item in report.blocking[:_SHOWN]]
    lines += [f"- Warning: {item}" for item in report.warnings[:_SHOWN]]
    for name in ("protected", "flagged"):
        if report.sections.get(name):
            lines += ["", f"Files under `paths.{name}`:", "", *report.sections[name].splitlines()[:_SHOWN]]
    return lines


def block(what: str, why: str, ran=(), proof=None, report=None, baseline=None) -> str:
    """The description `pr` owns, between its markers. ran is what proof.run_all returned, proof the
    red-first result, report the gate report, baseline the baseline judge's to_dict()."""
    parts = [START, "## What changes", "", _safe(what), "", "## Why", "", _safe(why), "", "## How it was tested", "",
             *_tested(ran, proof, baseline), "", "## Checks", "", *_checks(report), "", END]
    return "\n".join(parts)


def merge(existing: str | None, new: str) -> str:
    """existing with its marked block replaced by new. A description without one gets new at its end."""
    existing = existing or ""
    start, end = existing.find(START), existing.rfind(END)  # the last end marker: output may hold one
    if start >= 0 and end > start:
        return existing[:start] + new + existing[end + len(END):]
    return f"{existing.rstrip()}\n\n{new}" if existing.strip() else new


def find(slug: str, branch: str, base: str | None = None) -> dict | None:
    """The open pull request from this repo's branch, or None. When there is one into base it is that
    one; otherwise it is the only one there is, which `publish` moves to base."""
    found = [pr for pr in gh.pr_list(slug, head=branch, fields=gh.PR_FIELDS + ",isCrossRepository")
             if pr.get("headRefName") == branch and not pr.get("isCrossRepository")]  # a fork's branch is not ours
    found = [pr for pr in found if base and pr.get("baseRefName") == base] or found
    if len(found) > 1:
        raise CmemError(f"{branch} has more than one open pull request ({', '.join('#%s' % pr['number'] for pr in found)}). "
                        "Say which one with --base.")
    return found[0] if found else None


def changed(done: dict, base: str) -> str:
    """What to add to the line about an open pull request when `publish` changed more than its words."""
    return ((f", moved from {done['retargeted']} to {base}" if done["retargeted"] else "")
            + (", marked ready for review" if done["readied"] else ""))


def publish(repo, slug: str, branch: str, sha: str, base: str, title: str, block: str, draft: bool = False,
            retitle: bool = False, ready: bool = False) -> dict:
    """Push sha to origin's branch, then open the pull request or update the one that is open.

    Returns {"number", "url", "created", "draft", "retargeted", "readied"}. An open pull request keeps its title
    unless retitle is true, and keeps being a draft or not: only a new one takes draft, and ready takes
    an open one out of draft. One that goes into another branch is moved to base, because its description
    and its checks are about the change against base; "retargeted" is the branch it went into before.
    """
    listed = gitio.git(repo, "ls-remote", "origin", f"refs/heads/{branch}")
    there = listed.split()[0] if listed.strip() else ""
    if there and there != sha and not (gitio.ref_exists(repo, there) and gitio.is_ancestor(repo, there, sha)):
        raise CmemError(f"origin's {branch} is at {there[:12]}, which {sha[:12]} does not contain: the branch was "
                        "rebased or amended, or someone else pushed to it. `pr` never overwrites a branch. Pull "
                        "their commits in, or push the rewritten branch yourself, then run `pr` again.")
    if there != sha:
        gitio.push(repo, f"{sha}:refs/heads/{branch}")
    found = find(slug, branch, base)
    if found:
        with gh._shape("the open pull request"):
            done = {"number": found["number"], "url": found["url"], "created": False, "draft": bool(found.get("isDraft")),
                    "retargeted": found["baseRefName"] if found["baseRefName"] != base else None, "readied": False}
            if done["retargeted"]:
                gh.run(["pr", "edit", gh._pr(done["number"]), "--repo", gh._repo(slug), "--base",
                        gh._branch(base, "the base branch")])
            gh.pr_edit(slug, found["number"], title=title if retitle else None, body=merge(found.get("body"), block))
            if ready and done["draft"]:
                gh.run(["pr", "ready", gh._pr(done["number"]), "--repo", gh._repo(slug)])
                done.update(draft=False, readied=True)
        return done
    url = gh.pr_create(slug, base, branch, title, block, draft)
    number = re.search(r"/pull/(\d+)", url)
    return {"number": int(number[1]) if number else None, "url": url, "created": True, "draft": draft,
            "retargeted": None, "readied": False}
