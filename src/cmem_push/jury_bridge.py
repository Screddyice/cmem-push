"""Bridge to the LLM Jury module. jury.py runs this file as a script under the jury's own interpreter:

    <jury python> jury_bridge.py <path to the jury module>     request on stdin, one JSON line on stdout

It imports nothing from cmem_push and uses four names from the jury: ask_peer, chain, model_for and
outages. It checks that they exist before doing anything and exits 3 when one is missing, so a jury
update cannot turn into a silent wrong answer. When ask_peer gives no answer, the jury's FAILURE
note is read for the reason if the jury still has one; without it the reason is empty.

Requests:
    {"op": "reviewers", "author": A}
        -> {"ok": true, "chain": [peer], "outages": {peer: until}, "models": {peer: model or null}}
    {"op": "ask", "peer": P, "author": A, "instructions": "...", "content": "..."}
        -> {"ok": true, "peer", "model", "verdict", "summary", "findings", "seconds"}
        -> {"ok": false, "peer", "model", "kind", "reason", "seconds"} with kind "outage" (the jury
           lists the reviewer as out, so it was not asked), "no_answer" or "bad_answer"

One process asks one reviewer, because the jury keeps per-run state in module globals. The caller
sets the time limit and stops the whole process group when it runs out.

Exit codes: 0 the bridge worked (also when the reviewer gave no answer), 2 a bad request,
3 the jury could not be loaded, lacks a name, or failed while listing its reviewers. Every exit
prints its one JSON line: a fault inside chain, model_for or outages is caught, never a traceback.
"""
import importlib.util
import json
import os
import sys
import time

REQUIRED = ("ask_peer", "chain", "model_for", "outages")
VERDICTS = ("approve", "changes_requested")
USE = "review"


def main(argv):
    # Whatever the jury or a reviewer CLI prints goes to stderr. Only the answer goes to stdout.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def finish(code, answer):
        out.write(json.dumps(answer, default=str) + "\n")  # an odd value from the jury is shown, not a crash
        out.flush()
        if not answer.get("ok") and "error" in answer:
            sys.stderr.write("jury bridge: %s\n" % answer["error"])
        return code

    if len(argv) != 2:
        return finish(2, {"ok": False, "error": "usage: jury_bridge.py <path to the jury module>"})
    try:
        request = json.loads(sys.stdin.read())
        op, author = request["op"], request["author"]
        if op not in ("reviewers", "ask") or not isinstance(author, str):
            raise ValueError("op must be reviewers or ask, and author a string")
        asked = [request[key] for key in ("peer", "instructions", "content")] if op == "ask" else []
        if not all(isinstance(value, str) for value in asked):
            raise ValueError("peer, instructions and content must be strings")
    except (ValueError, KeyError, TypeError) as exc:
        return finish(2, {"ok": False, "error": "bad request: %s: %s" % (type(exc).__name__, exc)})
    try:
        jury = load(argv[1])
    except (Exception, SystemExit) as exc:  # a missing file, a missing dependency, or code that fails or exits on import
        return finish(3, {"ok": False, "error": "cannot load the jury module %s: %s: %s"
                                                % (argv[1], type(exc).__name__, exc)})
    missing = [name for name in REQUIRED if not callable(getattr(jury, name, None))]
    if missing:
        return finish(3, {"ok": False, "error": "the jury module has no %s; this bridge needs %s"
                                                % (", ".join(missing), ", ".join(REQUIRED))})
    if op == "reviewers":
        try:
            order = jury.chain(author, USE)
            if not isinstance(order, (list, tuple)) or not all(isinstance(peer, str) for peer in order):
                raise TypeError("chain did not return a list of reviewer names")
            listed = {"ok": True, "chain": list(order), "outages": _outages(jury),
                      "models": {peer: _model(jury, peer, author) for peer in order}}
        except (Exception, SystemExit) as exc:  # a list that cannot be trusted is no list: the caller stops
            return finish(3, {"ok": False, "error": "the jury failed while listing its reviewers: %s: %s"
                                                    % (type(exc).__name__, exc)})
        return finish(0, listed)
    return finish(0, ask(jury, author, *asked))


def _outages(jury):
    out = jury.outages()
    if not isinstance(out, dict):
        raise TypeError("outages did not return an object of reviewer names")
    return {str(peer): until for peer, until in out.items()}


def _model(jury, peer, author):
    model = jury.model_for(peer, USE, author)
    if model is not None and not isinstance(model, str):
        raise TypeError("model_for returned %s for %s, not a model name" % (type(model).__name__, peer))
    return model


def load(path):
    spec = importlib.util.spec_from_file_location("cmem_push_jury", path)
    if spec is None or spec.loader is None:
        raise ImportError("not a Python file")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def ask(jury, author, peer, instructions, content):
    answer = {"ok": False, "peer": peer, "model": None, "seconds": 0.0}
    started = time.monotonic()
    try:  # a fault anywhere inside the jury costs this reviewer, not the whole run
        if peer in _outages(jury):  # checked first: an outage list that cannot be read asks nobody
            try:
                answer["model"] = _model(jury, peer, author)
            except (Exception, SystemExit):
                pass  # it is out either way, and the caller skips it by name
            return dict(answer, kind="outage", reason="the jury lists it as in an outage")
        answer["model"] = _model(jury, peer, author)
        note = getattr(jury, "FAILURE", None)
        if isinstance(note, dict):
            note.clear()  # only a reason written by this call counts
        started = time.monotonic()
        result = jury.ask_peer(peer, instructions, content, USE, author)
    except (Exception, SystemExit) as exc:  # SystemExit: a reviewer's own wrapper may call sys.exit
        return dict(answer, kind="no_answer", seconds=round(time.monotonic() - started, 1),
                    reason="the jury raised %s: %s" % (type(exc).__name__, exc))
    answer["seconds"] = round(time.monotonic() - started, 1)
    if result is None:
        note = getattr(jury, "FAILURE", None)  # read again: the jury may have put a new note in its place
        reason = note.get("reason") if isinstance(note, dict) else None
        return dict(answer, kind="no_answer", reason=reason if isinstance(reason, str) else "")
    try:
        verdict, summary, findings = result["verdict"], result["summary"], result["findings"]
        shaped = (verdict in VERDICTS and isinstance(summary, str) and isinstance(findings, (list, tuple))
                  and all(isinstance(finding, str) and finding.strip() for finding in findings)
                  and bool(findings) == (verdict == "changes_requested"))
    except (KeyError, TypeError):
        shaped = False
    if not shaped:
        return dict(answer, kind="bad_answer", reason="the jury returned an answer in a shape this bridge does not know")
    return dict(answer, ok=True, verdict=verdict, summary=summary, findings=list(findings))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
