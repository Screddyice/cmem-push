"""Reviewers through the LLM Jury module, which is never imported here.

The jury needs its own interpreter, so every call runs jury_bridge.py under config.jury_python()
and talks JSON over stdin and stdout. One process asks one reviewer with a limit of ASK_SECONDS
and is stopped a little after it.

    run = jury.Run()                                 one per command run; it remembers who is out
    order = jury.reviewers(author, run)              who can review this author's work, in order
    result = jury.ask(peer, instructions, content, author, run)
        -> Answer(peer, model, verdict, summary, findings, seconds)
        -> Failure(peer, model, kind, reason, seconds)

The run is not optional in either call, so a skip or a timeout is always recorded somewhere a
report can read it. A Failure's kind says what the caller does next:
    skipped    signed out, out of credits, over a quota or usage limit, in an outage, or not
               installed. It is out for the rest of the run: ask records it in run.skipped and
               does not ask that reviewer again.
    timed_out  the reviewer is there but the input was too big for the time allowed. ask adds it
               to run.timed_out; ask again with less.
    failed     anything else. Try the next reviewer.
None of the three is a pass. A jury that cannot be run at all raises JuryError (exit 3).
"""
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import CmemError, config, jury_bridge, proc
from .secrets import has_secret

ASK_SECONDS = 200        # one reviewer, one answer
LIST_SECONDS = 30        # listing the reviewers asks no model
GRACE_SECONDS = 15       # extra time for the bridge, so the limit inside it fires first and says why
JURY_LIMIT_NOTE = ("the jury's own time limit for each reviewer applied, which is shorter than cmem-push's: "
                   "the jury has no run(timeout=...) the bridge could lift")
AVAILABILITY_HOURS = 24  # how long the router itself trusts a mark for auth, credits and quota
BRIDGE = Path(__file__).with_name("jury_bridge.py")
SKIPPED, TIMED_OUT, FAILED = "skipped", "timed_out", "failed"

# A reason can end in a line of a tool's own output, so a bare number or the word "billing" does not
# count: 401, 402 and 403 count beside an error word or their HTTP name, billing beside its problem.
_SKIP = re.compile(
    r"not (logged|signed) in|(log|sign) ?in (required|again|first)|please (log|sign) ?in|run /login|"
    r"authentication[ _](required|failed|error)|unauthori[sz]ed|"
    r"\b(http|status|error|code)\W{0,3}40[123]\b|\b40[123]\W{0,3}(unauthori[sz]ed|payment required|forbidden)|"
    r"invalid (api[ _-]?key|token|credentials)|(token|session) (has )?expired|"
    r"^\W*40[123]\W*$|usage limit|(?<![a-z])quotas?(?![a-z])|"
    r"out of (credits?|tokens|usage)|insufficient (credits?|balance|funds)|credit balance|"
    r"not included in your|payment required|billing (hard )?limit|billing (error|issue|problem)|"
    r"spend(ing)? limit|not installed|could not start", re.I)
_TIMED_OUT = re.compile(r"timed out", re.I)
# Which maker a model or reviewer name belongs to. The first match wins.
_FAMILIES = (("claude", "anthropic"), ("fable", "anthropic"), ("opus", "anthropic"), ("sonnet", "anthropic"),
             ("haiku", "anthropic"), ("gpt", "openai"), ("codex", "openai"), ("grok", "xai"),
             ("gemini", "google"), ("composer", "cursor"), ("swe", "cognition"), ("devin", "cognition"))


class JuryError(CmemError):
    """The jury could not be run at all. Blocked (exit 3), never a pass."""


BOOKS = threading.RLock()  # the lanes of one review share its Run: every change to one, and a read of skipped, holds it


@dataclass
class Run:
    """What one command run has learned about its models. The caller makes one and passes it on."""
    skipped: dict[str, str] = field(default_factory=dict)  # reviewer -> why it is out for the rest of the run
    timed_out: list[str] = field(default_factory=list)     # one entry per timeout; that reviewer may be asked again
    notes: list[str] = field(default_factory=list)         # things the report should say, such as an unreadable file
    jev_cost: float = 0.0
    jev_calls: int = 0

    def skip(self, peer: str, reason: str) -> None:
        with BOOKS:
            self.skipped.setdefault(peer, reason)  # the first reason is the one reported

    def note(self, text: str) -> None:
        """A note the report should say once."""
        with BOOKS:
            if text not in self.notes:
                self.notes.append(text)

    def count_jev(self, cost: float | None) -> None:
        """One more JEV call. A cost JEV did not report (None) is unknown, not free: the report says so."""
        with BOOKS:
            self.jev_calls += 1
            if cost is not None:
                self.jev_cost += cost
            else:
                self.note("JEV reported no cost for at least one call; jev_cost leaves those calls out")


@dataclass(frozen=True)
class Answer:
    peer: str
    model: str | None  # None means the reviewer's own default model
    verdict: str       # approve or changes_requested
    summary: str
    findings: list[str]
    seconds: float


@dataclass(frozen=True)
class Failure:
    peer: str
    model: str | None
    kind: str  # SKIPPED, TIMED_OUT or FAILED
    reason: str
    seconds: float


def family(name: str | None) -> str | None:
    lowered = (name or "").lower()
    return next((maker for key, maker in _FAMILIES if key in lowered), None)


def classify(reason: str) -> str:
    """The kind of failure a reason describes. A timeout wins over a skip word in the same reason:
    a skip takes the reviewer out for the whole run, and one that really is out says so when asked again."""
    if _TIMED_OUT.search(reason or ""):
        return TIMED_OUT
    return SKIPPED if _SKIP.search(reason or "") else FAILED


def reviewers(author: str, run: Run) -> list[str]:
    """The reviewers for this author's work, in the jury's order. Never the author or a reviewer on
    the author's model family. A reviewer that is out is left out, and run records why. When the
    author's family is not known, only the author itself can be left out, and run.notes says so."""
    listed = _bridge({"op": "reviewers", "author": author}, LIST_SECONDS)
    if listed is None:
        raise JuryError(f"the jury did not list its reviewers in {LIST_SECONDS}s")
    order, models, out = listed.get("chain"), listed.get("models"), listed.get("outages")
    if (not isinstance(order, list) or not all(isinstance(peer, str) and peer for peer in order)
            or not isinstance(models, dict) or not isinstance(out, dict)):
        raise JuryError(f"the jury bridge listed reviewers in an unknown shape: {str(listed)[:200]}")
    marks, mine = _availability(run), family(author)
    unknown = f"the author {author} has no known model family, so only {author} itself was left out"
    if mine is None and unknown not in run.notes:
        run.notes.append(unknown)
    for peer in order:
        if peer in out:
            run.skip(peer, "the jury lists it as in an outage")
        elif peer in marks:
            run.skip(peer, marks[peer])
    return [peer for peer in order if peer != author and peer not in run.skipped
            and (mine is None or family(models.get(peer) or peer) != mine)]


def ask(peer: str, instructions: str, content: str, author: str, run: Run,
        timeout: float = ASK_SECONDS) -> Answer | Failure:
    """One reviewer's answer to instructions + content, or how it failed. It keeps the run's books:
    a reviewer the run already skipped is not asked again, a skip is recorded for the rest of the
    run and each timeout is added to run.timed_out."""
    if has_secret(instructions) or has_secret(content):
        raise JuryError(f"the text for reviewer {peer} matches a secret pattern; nothing was sent")
    if peer in run.skipped:
        return Failure(peer, None, SKIPPED, run.skipped[peer], 0.0)
    result = _ask(peer, instructions, content, author, timeout, run)
    if isinstance(result, Failure) and result.kind == SKIPPED:
        run.skip(peer, result.reason)
    elif isinstance(result, Failure) and result.kind == TIMED_OUT:
        with BOOKS:
            run.timed_out.append(peer)
    return result


def _ask(peer: str, instructions: str, content: str, author: str, timeout: float, run: Run) -> Answer | Failure:
    started = time.monotonic()
    said = _bridge({"op": "ask", "peer": peer, "author": author, "instructions": instructions,
                    "content": content, "limit": timeout}, timeout + min(GRACE_SECONDS, timeout / 10))
    if said is None:
        return Failure(peer, None, TIMED_OUT, f"no answer in {timeout}s", round(time.monotonic() - started, 1))
    if said.get("time_limit") == "jury":
        run.note(JURY_LIMIT_NOTE)
    try:
        model, seconds = said["model"], float(said["seconds"])
        if said["ok"] is True:
            if not jury_bridge.shaped(said):  # the bridge refuses a reviewer's malformed review, so this one is broken
                raise ValueError("not a review")
            return Answer(peer, model, said["verdict"], said["summary"], list(said["findings"]), seconds)
        reason = str(said["reason"] or "") or "no usable reply, and the jury gave no reason"
        kind = SKIPPED if said["kind"] == "outage" else classify(reason)
    except (KeyError, TypeError, ValueError):
        raise JuryError(f"the jury bridge answered in an unknown shape: {str(said)[:200]}") from None
    return Failure(peer, model, kind, reason, seconds)


def _bridge(request: dict, timeout: float) -> dict | None:
    """Run the bridge once and return its answer. None when the time ran out."""
    python, module = config.jury_python(), config.jury_module()
    if python is None or not Path(python).is_file():
        raise JuryError(f"the jury's Python was not found ({python}): set CMEM_PUSH_JURY_PYTHON")
    done = proc.run([str(python), str(BRIDGE), str(module)], input=json.dumps(request), timeout=timeout)
    if done.timed_out:
        return None
    if done.missing:
        raise JuryError(f"the jury's Python could not be started: {python}: {done.err.strip()}")
    answer = None
    for line in reversed(done.out.strip().splitlines()):
        try:
            answer = json.loads(line)
            break
        except ValueError:
            continue
    if not isinstance(answer, dict):
        last = (done.err.strip().splitlines() or ["nothing on stderr"])[-1]
        raise JuryError(f"the jury bridge printed no answer (exit {done.code}): {last[:300]}")
    if done.code != 0 or "error" in answer:
        raise JuryError(f"the jury bridge could not run (exit {done.code}): {answer.get('error', 'no reason given')}")
    return answer


def _availability(run: Run) -> dict[str, str]:
    """Providers the router's availability file marks as out, each with the reason: every model
    listed for it is not ok, and each mark is recent and not a passing rate limit. The file is
    {provider CLI: {model: mark}}, and the router's name for a provider CLI (codex, cursor, devin)
    is the jury's name for that reviewer, so its keys are compared with reviewer names as they are."""
    path = Path(os.environ.get("CMEM_PUSH_AVAILABILITY") or "~/.local/state/model-routing/availability.json")
    path, out = path.expanduser(), {}
    if not path.is_file():
        return out  # no router on this machine
    try:
        data = json.loads(path.read_text())
        providers = list(data.items())
    except (OSError, ValueError, AttributeError) as exc:
        run.notes.append(f"could not read the availability file {path}: {type(exc).__name__}; it skipped nobody")
        return {}
    oldest = time.time() - AVAILABILITY_HOURS * 3600
    for provider, models in providers:
        try:  # one provider's entry that cannot be read says nothing about the others
            marks = list(models.values())
            if marks and all(mark["ok"] is False and mark.get("kind") != "rate_limit"
                             and float(mark.get("checked") or 0) >= oldest for mark in marks):
                out[provider] = (f"the router marks every {provider} model unavailable "
                                 f"({str(marks[0].get('reason') or marks[0].get('kind') or 'no reason given')[:80]})")
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            run.notes.append(f"could not read the availability file's entry for {provider}: "
                             f"{type(exc).__name__}; it did not skip {provider}")
    return out
