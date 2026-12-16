"""May this commit or pull request move on, and if not, every reason. The decision itself is TypeScript, in
decide/, because its types rule out the wrong states a reviewer would otherwise have to find. Python reads
GitHub, sends the facts and gets the decision:

    answers = decision.ask([decision.about_pull(facts, onto, asks), ...])      one process for the whole list

Each answer has "reasons", and an empty list means yes. One about checks also has "failing" and "waiting"
(names); one about a status has "state" (None: none that counts), "description" and "ignored" (accounts whose
status did not count); one about a pull request has "checks", "review" and "preflight", each such an answer,
or None for a draft that was not read. Triage asks again after every reviewer, so it keeps one process open:

    with decision.conversation() as ask:
        ask([decision.about_triage(...)])                                       as often as needed

Its answer has "do" ("ask" the next reviewer, "settle" with "verdict", or "block" with "reason"), and
"opinions" with what JEV said of each. One about a release has "do" ("hold", "file" when only issues are missing,
or "release"), "reasons", and "findings" with "holds" and "why" for each. Node that is missing, too old, stopped or that answers in another
shape raises DecisionError (exit 3): no answer is never an answer without reasons.
"""
import json
import os
import re
from contextlib import contextmanager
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


def about_triage(verdicts: dict, threshold: float, rounds: int, opinions: list[dict], reviewers: str) -> dict:
    """verdicts is triage.verdicts. An opinion is one of its names and the reviewer's "reason" and "findings",
    with JEV's "answer" to it as JEV sent it. reviewers is "left", "none left" or "none answered"."""
    return {"ask": "triage", "threshold": threshold, "rounds": rounds, "reviewers": reviewers,
            "verdicts": [{"name": name, "next": spec["next"]} for name, spec in verdicts.items()],
            "opinions": [{**{key: said[key] for key in ("reviewer", "verdict", "reason", "answer")},
                          "findings": [{"label": "none" if each.flagged else each.severity, "text": each.text}
                                       for each in said["findings"]]} for said in opinions]}


def about_release(findings, threshold: float) -> dict:
    """Each finding has its "text", its "state" from the proof, "answer" (what JEV sent about its harm, or a
    text saying why it was not asked) and "issue" (a number, or None while none is filed)."""
    return {"ask": "release", "threshold": threshold,
            "findings": [{key: one[key] for key in ("text", "state", "answer", "issue")} for one in findings]}


def ask(questions: list[dict]) -> list[dict]:
    """The answers, in the order of the questions."""
    if not questions:
        return []
    return _answers(questions, proc.run([node(), str(PROGRAM)], input=json.dumps({"questions": questions}),
                                        timeout=TIMEOUT))


@contextmanager
def conversation():
    """ask() for questions that depend on earlier answers: one process, started at the first one."""
    with proc.Talk([node(), str(PROGRAM)], TIMEOUT) as talk:
        yield lambda questions: _answers(questions, talk.ask(json.dumps({"questions": questions})))


def _answers(questions: list[dict], done) -> list[dict]:
    try:
        said = json.loads(done.out)
        if done.code == 0 and "error" not in said and len(said["answers"]) == len(questions):
            return [_READ[question["ask"]](answer, question) for question, answer in zip(questions, said["answers"])]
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


def _checks(answer: dict, _question=None) -> dict:
    return {"reasons": _reasons(answer), "failing": _texts(answer["failing"]), "waiting": _texts(answer["waiting"])}


def _status(answer: dict, _question=None) -> dict:
    state, (description,) = answer["state"], _texts([answer["description"]])
    if state is not None:
        _texts([state])
    return {"reasons": _reasons(answer), "state": state, "description": description, "ignored": _texts(answer["ignored"])}


def _land(answer: dict, _question=None) -> dict:
    parts = {"checks": _checks, "review": _status, "preflight": _status}
    return {"reasons": _reasons(answer),
            **{key: None if answer[key] is None else read(answer[key]) for key, read in parts.items()}}


def _triage(answer: dict, question: dict) -> dict:
    """A verdict has to be one of the repo's own with its own next step, and one that lands has no gap."""
    found, heard = answer["outcome"], answer["opinions"]
    if found["do"] not in ("ask", "settle", "block") or len(heard) != len(question["opinions"]):
        raise TypeError("not an outcome")
    for one in heard:
        _texts([one["jev"], *one["minor"], *([] if one["but"] is None else [one["but"]])])
        if type(one["sure"]) is not bool or type(one["confidence"]) not in (int, float):
            raise TypeError("not what JEV said")
    out = {"do": found["do"], "opinions": heard}
    if found["do"] == "block":
        out["reason"] = "; ".join(_texts(found["reasons"]))
        if not out["reason"]:
            raise TypeError("ended without a reason")
    if found["do"] == "settle":
        verdict = found["verdict"]
        gaps = _texts(verdict.get("gaps", []))
        if ({"name": verdict["name"], "next": verdict["next"]} not in question["verdicts"] or (verdict["next"] == "land" and gaps)
                or type(verdict["confidence"]) not in (int, float)):
            raise TypeError("not a verdict")
        out["verdict"] = {**{key: verdict[key] for key in ("name", "next", "confidence")},
                          "reason": _texts([verdict["reason"]])[0], "gaps": gaps}
    return out


def _release(answer: dict, question: dict) -> dict:
    """What is decided for all has to agree with what is said of each, and nothing is released without its issue."""
    found, asked = answer["findings"], question["findings"]
    if len(found) != len(asked) or any(type(one["holds"]) is not bool for one in found):
        raise TypeError("not what each finding comes to")
    held = [one for one in found if one["holds"]]
    unfiled = [one for one, sent in zip(found, asked)
               if not one["holds"] and sent["state"] == "confirmed" and sent["issue"] is None]
    reasons = _texts(answer["reasons"])
    if answer["do"] != ("hold" if held else "file" if unfiled else "release") or len(reasons) != len(held):
        raise TypeError("not a decision about a release")
    return {"do": answer["do"], "reasons": reasons,
            "findings": [{"holds": one["holds"], "why": _texts([one["why"]])[0]} for one in found]}


_READ = {"checks": _checks, "status": _status, "land": _land, "triage": _triage, "release": _release}
