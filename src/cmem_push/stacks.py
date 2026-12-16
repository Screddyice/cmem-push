"""Pull requests stacked on each other: which one a PR waits for, and the order they land in.

A PR is stacked on another open PR when its base is that PR's head branch. The parent has to land
first; the child is then retargeted to the base branch and checked again. A PR that cannot land
holds up only the PRs stacked on it, never the rest of the queue.
"""


def parent(facts: dict, looked: list[dict]):
    """The number of the open PR this one is stacked on, or None. A fork's branch of the same name is not
    the base branch here, so a fork is never a parent. Two candidates: the lower number."""
    found = [other["number"] for other in looked
             if other["number"] != facts["number"] and not other["fork"] and other["head"] == facts["base"]]
    return min(found) if found else None


def order(looked: list[dict]) -> list[dict]:
    """Every PR once as {"facts", "parent", "loop"}: lowest number first, but never before the PR it is
    stacked on. loop is True for PRs stacked in a circle and for whatever is stacked on those: none of
    them can ever reach the base branch."""
    by = {facts["number"]: facts for facts in looked}
    up = {number: parent(facts, looked) for number, facts in by.items()}

    def loops(number) -> bool:
        seen = set()
        while number is not None and number not in seen:
            seen.add(number)
            number = up[number]
        return number is not None

    out, done = [], set()

    def emit(number) -> None:
        if number in done:
            return
        done.add(number)
        loop = loops(number)
        if up[number] is not None and not loop:
            emit(up[number])
        out.append({"facts": by[number], "parent": up[number], "loop": loop})

    for number in sorted(by):
        emit(number)
    return out
