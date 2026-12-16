"""May this commit or pull request move on, and if not, every reason. The decision itself is TypeScript, in
decide/, because its types rule out the wrong states a reviewer would otherwise have to find. Python reads
GitHub, sends the facts and gets the decision:

    answers = decision.ask([decision.about_pull(facts, onto, asks), ...])      one process for the whole list

Each answer has "reasons", and an empty list means yes. One about checks also has "failing" and "waiting"
(names); one about a status has "state" (None: none that counts), "description" and "ignored" (accounts whose
status did not count); one about a pull request has "checks", "review" and "preflight", each such an answer,
or None for a draft that was not read. Node that is missing, too old, stopped or that answers in another
shape raises DecisionError (exit 3): no answer is never an answer without reasons.
"""
import json
import os
import re
from pathlib import Path

from . import CmemError, proc

PROGRAM = Path(__file__).with_name("decide") / "main.mts"
TIMEOUT = 60  # seconds for one batch, which takes well under one
NEEDS = "Node 22.18 or newer in the 22 line, or 23.6 and later"  # the first that run TypeScript without a flag
_SETTER = {True: "trusted", False: "untrusted", None: "unknown"}


class DecisionError(CmemError):
    """There is no decision. Blocked (exit 3), never a yes."""


def node() -> str:
    return os.environ.get("CMEM_PUSH_NODE") or "node"


def usable(version: str) -> bool:
    """Whether the Node that printed this version runs TypeScript as it is."""
    found = re.match(r"v(\d+)\.(\d+)\.", version)
    major, minor = (int(found[1]), int(found[2])) if found else (0, 0)
    return (major == 22 and minor >= 18) or (major == 23 and minor >= 6) or major >= 24


def settled(statuses, trust, *contexts) -> list[dict]:
    """The statuses, newest first, each with whether the account that set it counts. trust is asked only about
    these contexts, and in each only down to the first that counts: every question may be a call to GitHub."""
    found, done = [], set()
    for status in statuses:
        context, setter = status["context"], "unasked"
        if context in contexts and context not in done:
            setter = _SETTER[trust(status["creator"], context)]
            done |= {context} if setter == "trusted" else set()
        found.append({**{key: status[key] for key in ("context", "state", "description", "creator")}, "setter": setter})
    return found


def about_checks(sha: str, runs, statuses) -> dict:
    """runs as workflows.checks_of_code gives them, statuses as gh.statuses does."""
    return {"ask": "checks", "commit": {"sha": sha, "runs": runs, "statuses": settled(statuses, None)}}


def about_status(sha: str, statuses, context: str, trust) -> dict:
    return {"ask": "status", "context": context, "commit": {"sha": sha, "statuses": settled(statuses, trust, context)}}


def about_pull(facts: dict, onto: str, asks: int) -> dict:
    """facts as staging.look names them, with "runs" (see about_checks) and "statuses" that went through
    settled() for the review and the preflight status; others are refused. asks is how often GitHub was asked
    again whether it can be merged."""
    if facts["draft"] and not facts["ours"]:
        return {"ask": "land", "onto": onto, "pull": {"draft": "theirs"}}
    return {"ask": "land", "onto": onto, "pull": {
        "draft": "ours" if facts["draft"] else "no", "asks": asks, "parked": facts.get("parked") or "",
        **{key: facts[key] for key in ("labels", "base", "mergeable")},
        "commit": {key: facts[key] for key in ("sha", "runs", "statuses")}}}


def ask(questions: list[dict]) -> list[dict]:
    """The answers, in the order of the questions."""
    if not questions:
        return []
    done = proc.run([node(), str(PROGRAM)], input=json.dumps({"questions": questions}), timeout=TIMEOUT)
    try:
        said = json.loads(done.out)
        if done.code == 0 and len(said["answers"]) == len(questions):
            return [_READ[question["ask"]](answer) for question, answer in zip(questions, said["answers"])]
        why = str(said.get("error") or f"it answered {len(said['answers'])} of {len(questions)} questions")
    except (ValueError, TypeError, KeyError, AttributeError):
        why = _why(done)
    raise DecisionError(f"nothing was decided ({node()}, exit {done.code}): {why[:300]}")


def _why(done) -> str:
    if done.missing:
        return f"Node was not found. This needs {NEEDS}: install it, or name it in CMEM_PUSH_NODE"
    version = proc.run([node(), "--version"], timeout=TIMEOUT).out.strip()
    if not done.timed_out and not usable(version):
        return f"it is {version or 'no Node'}, and this needs {NEEDS}"
    return (done.err.strip().splitlines() or ["it answered in an unknown shape"])[-1]


def _texts(value) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise TypeError("not a list of text")
    return value


def _reasons(answer: dict) -> list[str]:
    """[] for a yes. A yes with reasons, a no without one, and anything else is no decision."""
    may, why = answer["decision"]["may"], _texts(answer["decision"].get("reasons", []))
    if (may is True and not why) or (may is False and why):
        return why
    raise TypeError("not a decision")


def _checks(answer: dict) -> dict:
    return {"reasons": _reasons(answer), "failing": _texts(answer["failing"]), "waiting": _texts(answer["waiting"])}


def _status(answer: dict) -> dict:
    state, (description,) = answer["state"], _texts([answer["description"]])
    if state is not None:
        _texts([state])
    return {"reasons": _reasons(answer), "state": state, "description": description, "ignored": _texts(answer["ignored"])}


def _land(answer: dict) -> dict:
    parts = {"checks": _checks, "review": _status, "preflight": _status}
    return {"reasons": _reasons(answer),
            **{key: None if answer[key] is None else read(answer[key]) for key, read in parts.items()}}


_READ = {"checks": _checks, "status": _status, "land": _land}
