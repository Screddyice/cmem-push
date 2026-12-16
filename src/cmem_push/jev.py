"""JEV over stdio: one bounded decision per call, through the launcher named by CMEM_PUSH_JEV.

decide(text, questions, context=None, timeout=30) returns {"answers", "cost", "clipped"}, or None
when JEV could not answer. must_decide is the same call but raises JevError (exit 3) saying why.
A None is never a pass: the caller stops or raises. Each call may be billed, so it is sent once and
never retried, not even after a timeout. cost is in dollars, or None when JEV reported no usable
number: an unknown cost is not a free call, so a caller that adds costs up says when one is missing.

Question shapes (ids match ^[a-z][a-z0-9_]{0,63}$, at most 10 a call):
    {"type": "choice", "criteria": {label: description}, "instructions": "..."}
        answers {"choice", "confidence", "probabilities"}; read it with settled()
    {"type": "noul", "criteria": {"true": "...", "false": "..."}, "instructions": "..."}
        answers {"noul": <probability of true>}; read it with probability()

Text that matches the secret pattern (secrets.py) is refused here, before anything leaves the machine.
"""
import json
import math
import re

from . import CmemError, config, proc
from .secrets import SECRET, has_secret  # noqa: F401  (callers may take has_secret from here)

TEXT_LIMIT = 29_000     # characters of text JEV is sent
CONTEXT_LIMIT = 20_000  # characters of context
REQUEST_BYTES = 60_000  # the whole request, as sent
MAX_QUESTIONS = 10
QUESTION_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class JevError(CmemError):
    """JEV could not be asked or did not answer. Blocked (exit 3), never a pass. refused is True when
    the request was stopped before sending, which decide() never turns into a None. answered is True
    when JEV replied and the reply could not be used; cost is then what that reply said it cost, or None,
    and usable holds the answers of that reply that could be used, by question id."""

    def __init__(self, message: str, refused: bool = False, answered: bool = False, cost: float | None = None,
                 usable: dict | None = None):
        super().__init__(message, exit_code=3)
        self.refused, self.answered, self.cost, self.usable = refused, answered, cost, dict(usable or {})


def decide(text, questions, context=None, timeout=30) -> dict | None:
    """JEV's answers, or None when it could not answer. A secret in the request still raises."""
    try:
        return must_decide(text, questions, context, timeout)
    except JevError as exc:
        if exc.refused:
            raise
        return None


def must_decide(text, questions, context=None, timeout=30) -> dict:
    """JEV's answers as {"answers": {id: answer}, "cost": dollars or None, "clipped": bool}, or JevError."""
    arguments, clipped = _arguments(text, questions, context)
    launcher = config.jev_launcher()
    if not launcher.is_file():
        raise JevError(f"JEV launcher not found: {launcher}")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "cmem-push", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "jev_decide", "arguments": arguments}},
    ]
    done = proc.run([str(launcher)], input="".join(json.dumps(m) + "\n" for m in messages), timeout=timeout)
    if done.missing:
        raise JevError(f"JEV launcher could not be started: {launcher}: {done.err.strip()}")
    if done.timed_out:  # the request may have been billed: say so, and leave any retry to a person
        raise JevError(f"JEV timed out after {timeout}s; the request may have been billed and is not asked again")
    result = _result(done)
    answers = result.get("answers")
    if not isinstance(answers, dict):
        raise JevError("JEV replied without an answers object")
    missing = [name for name in questions if not (isinstance(answers.get(name), dict) and answers[name])]
    if missing:  # an empty object is no answer either
        raise JevError(f"JEV gave no answer for: {', '.join(missing)}")
    usage = result.get("usage")
    cost = usage.get("cost") if isinstance(usage, dict) else None
    known = isinstance(cost, (int, float)) and not isinstance(cost, bool) and math.isfinite(cost) and cost >= 0
    cost = float(cost) if known else None
    broken = [name for name, asked in questions.items()  # a score that is not a number must not look answered
              if isinstance(asked, dict) and asked.get("type") == "noul" and probability(answers[name]) is None]
    if broken:  # the call was made and may have been billed, so the error carries what it cost
        raise JevError(f"JEV gave no usable answer for: {', '.join(broken)}", answered=True, cost=cost,
                       usable={name: answers[name] for name in questions if name not in broken})
    return {"answers": answers, "cost": cost, "clipped": clipped}


def would_cut(text, questions, context=None) -> bool:
    """Whether JEV would read less than the whole text or context: its limits are in characters
    and, for the request as sent, in bytes. Sends nothing. A caller whose answer depends on all of
    the text asks this first, because a cut can remove the one line that matters."""
    return _arguments(text, questions, context)[1]


def _arguments(text, questions, context) -> tuple[dict, bool]:
    """The jev_decide arguments, cut to JEV's limits, and whether anything was cut."""
    if not isinstance(questions, dict) or not 1 <= len(questions) <= MAX_QUESTIONS:
        raise ValueError(f"questions must be an object of 1 to {MAX_QUESTIONS} questions")
    bad = [name for name in questions if not (isinstance(name, str) and QUESTION_ID.match(name))]
    if bad:
        raise ValueError(f"question ids must match {QUESTION_ID.pattern}: {bad}")
    text, context = str(text or ""), None if context is None else str(context)
    if has_secret(text) or has_secret(context or "") or has_secret(json.dumps(questions, ensure_ascii=False)):
        raise JevError("the text for JEV matches a secret pattern; nothing was sent", refused=True)
    state = {"text": text[:TEXT_LIMIT]}
    if context is not None:
        state["context"] = context[:CONTEXT_LIMIT]
    arguments = {"state": state, "questions": questions}
    low, high = 0, len(state["text"])  # the longest text with which the request still fits
    if _size(arguments) > REQUEST_BYTES:
        while low < high:
            middle = (low + high + 1) // 2
            state["text"] = text[:middle]
            low, high = (middle, high) if _size(arguments) <= REQUEST_BYTES else (low, middle - 1)
        state["text"] = text[:low]
        if _size(arguments) > REQUEST_BYTES:
            raise JevError(f"the questions and context alone are over JEV's {REQUEST_BYTES:,} byte limit")
    return arguments, state["text"] != text or (context is not None and state["context"] != context)


def _size(arguments: dict) -> int:
    return len(json.dumps(arguments).encode())


def _result(done: proc.Result) -> dict:
    """The tool result from the launcher's output, or JevError saying what came back instead."""
    for line in done.out.splitlines():
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if isinstance(reply, dict) and reply.get("id") == 1 and "error" in reply:
            raise JevError(f"JEV refused the handshake: {_short(reply['error'])}")  # whatever follows is not trusted
        if not isinstance(reply, dict) or reply.get("id") != 2:
            continue
        if "error" in reply or not isinstance(reply.get("result"), dict):
            raise JevError(f"JEV refused the call: {_short(reply.get('error') or 'no result')}")
        result = reply["result"]
        texts = [part.get("text") for part in result.get("content") or [] if isinstance(part, dict)]
        said = "".join(text for text in texts if isinstance(text, str))
        if result.get("isError"):
            raise JevError(f"JEV answered with an error: {_short(said)}")
        body = result.get("structuredContent")
        if body is None:
            try:
                body = json.loads(said)
            except ValueError:
                raise JevError(f"JEV's answer was not JSON: {_short(said)}") from None
        if not isinstance(body, dict):
            raise JevError("JEV's answer was not a JSON object")
        return body
    raise JevError(f"JEV gave no answer (exit {done.code}): {_short(done.err) or 'nothing on stderr'}")


def _short(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return SECRET.sub("[redacted]", " ".join(text.split()))[:300]


def settled(answer, threshold=0.80, gap=0.20) -> str | None:
    """The label of a choice answer, or None when JEV is unsure: confidence under the threshold, the top
    two probabilities closer than the gap, a choice that is not the likeliest label, the label
    needs_review, or an answer in another shape."""
    try:
        odds = sorted((float(value) for value in answer["probabilities"].values()), reverse=True)
        sure = float(answer["confidence"]) >= threshold and (len(odds) < 2 or round(odds[0] - odds[1], 6) >= gap)
        choice = answer["choice"]
        sure = sure and float(answer["probabilities"][choice]) == odds[0]  # its own odds must back the choice
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return choice if sure and isinstance(choice, str) and choice != "needs_review" else None


def probability(answer) -> float | None:
    """The probability of true in a noul answer, or None when the answer does not hold one."""
    value = answer.get("noul") if isinstance(answer, dict) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1:
        return float(value)
    return None
