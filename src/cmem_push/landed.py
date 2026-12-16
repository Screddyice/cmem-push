"""The parts of a split change that have already landed, so `pr` goes on from there.

    done = landed.parts(slug, "feat", "staging")     # [{"number", "pull_request", "url", "commit"}]
    landed.require(repo, "feat", "staging", head, done)

A part has landed when its pull request (from <branch>-part-<k>) was merged into the base. Without this
a later run would build the stack from part 1 again and open a second pull request for work that is
already in the base.
"""
from . import CmemError, gh, gitio

FIELDS = "number,url,state,baseRefName,headRefName,isCrossRepository,mergeCommit"


def parts(slug: str, branch: str, base: str) -> list[dict]:
    """The parts that landed in base, from part 1 up to the first that did not. A stack lands bottom up."""
    found = []
    while True:
        name = f"{branch}-part-{len(found) + 1}"
        merged = [pr for pr in gh.pr_list(slug, head=name, state="merged", fields=FIELDS)
                  if pr.get("state") == "MERGED" and pr.get("headRefName") == name
                  and pr.get("baseRefName") == base and not pr.get("isCrossRepository")]
        if not merged:
            return found
        with gh._shape("the merged pull request"):
            last = max(merged, key=lambda pr: pr["number"])  # the branch name may have been used before
            found.append({"number": len(found) + 1, "pull_request": last["number"], "url": last["url"],
                          "commit": (last.get("mergeCommit") or {}).get("oid") or ""})


def require(repo, branch: str, base: str, head: str, done: list[dict]) -> None:
    """Stop (exit 3) when head does not hold a part that landed: measured from the old base, the change
    would still contain it."""
    missing = [part for part in done if not (part["commit"] and gitio.ref_exists(repo, part["commit"])
                                             and gitio.is_ancestor(repo, part["commit"], head))]
    if missing:
        raise CmemError(f"part {missing[0]['number']} of {branch} (#{missing[0]['pull_request']}) has landed in {base}, and "
                        f"{branch} does not hold that yet. Bring {branch} up to date first (git merge origin/{base}), "
                        "then run `pr` again and it goes on with the parts that are left. If README.md conflicts, your "
                        "side already holds the words that landed. Nothing was pushed or opened.")
