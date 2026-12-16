"""Fake LLM Jury module for tests. The bridge loads it by path, as it loads the real one.

State file (JSON, path in CMEM_PUSH_FAKE_JURY_STATE), every key optional:
    {"chain": ["codex", "devin"],              what chain(author, use) returns, as is
     "models": {"devin": "swe-2-flash-medium"},
     "outages": {"codex": 4102444800},         peer -> until, as outages() returns
     "peers": {"devin": {...}},                what ask_peer does for each peer, see below
     "missing": ["outages"],                   names this module does not define, as after a jury update
     "stale_failure": "usage limit",           a reason left in FAILURE before anything is asked
     "raises": {"outages": "boom"},            chain, model_for or outages raises RuntimeError with that message
                                               ("exit" calls sys.exit(7) in its place)
     "outages_shape": [1],                     what outages() returns, as is, in place of "outages"
     "import_error": "No module named x",      raise ImportError when loaded
     "run_default": 150}                       the default timeout of run(command, *, cwd, env=None, text=None,
                                               timeout=70), which this module defines as the real jury does
                                               (default 70; "missing": ["run"] takes it away)

A peer entry may also hold {"runs": [70, 150, 5, null]}: before anything else, ask_peer calls run once
per item with that timeout (null leaves the default), as the jury starts a reviewer CLI or a git helper.
Each run call is logged as {"call": "run", "timeout": <the timeout it got>}.

A peer entry is a review ({"verdict", "summary", "findings"}), {"fail": "<reason>"} to return None
with that reason in FAILURE ("rebind": true puts a new FAILURE object in place of the old one, as a
later jury might), {"none": true} to return None with no reason, {"sleep": seconds},
{"shape": <anything>} to return that value as is, {"raise": "message"} to raise RuntimeError,
{"exit": code} to call sys.exit as a reviewer's own CLI wrapper might, or {"print": "text"} merged
into any of them to write text to stdout first, once as Python does and once straight to file
descriptor 1 as a reviewer CLI would. A peer with no entry returns None with the reason
"not installed". {"when": {"<text>": {...}}} in a peer entry: when the content sent holds that text, that
entry is used in place of this one (the first text found wins).

Every call is appended to a JSONL log (<state file>.log) as {"call", "pid", ...arguments}.
"""
import json
import os
import sys
import time

_PATH = os.environ.get("CMEM_PUSH_FAKE_JURY_STATE", "")
with open(_PATH, encoding="utf-8") as _fh:
    _STATE = json.load(_fh)
if _STATE.get("import_error"):
    raise ImportError(_STATE["import_error"])

FAILURE = {"reason": _STATE["stale_failure"]} if "stale_failure" in _STATE else {}


def _log(call, **fields):
    with open(_PATH + ".log", "a", encoding="utf-8") as log:
        log.write(json.dumps({"call": call, "pid": os.getpid(), **fields}) + "\n")


def _raise(name):
    if name in _STATE.get("raises", {}):
        if _STATE["raises"][name] == "exit":
            sys.exit(7)
        raise RuntimeError(_STATE["raises"][name])


def chain(author, use):
    _log("chain", author=author, use=use)
    _raise("chain")
    return _STATE.get("chain", [])


def model_for(peer, use, author):
    _raise("model_for")
    return _STATE.get("models", {}).get(peer)


def outages(now=None):
    _log("outages")
    _raise("outages")
    return _STATE["outages_shape"] if "outages_shape" in _STATE else dict(_STATE.get("outages", {}))


def ask_peer(peer, instructions, content, use, author):
    _log("ask_peer", peer=peer, instructions=instructions, content=content, use=use, author=author)
    entry = _STATE.get("peers", {}).get(peer, {"fail": "not installed"})
    entry = next((other for text, other in entry.get("when", {}).items() if text in content), entry)
    for seconds in entry.get("runs", []):
        run(["reviewer"], cwd=".") if seconds is None else run(["reviewer"], cwd=".", timeout=seconds)
    if "print" in entry:
        print(entry["print"], flush=True)
        os.write(1, (entry["print"] + "\n").encode())
    if "sleep" in entry:
        time.sleep(entry["sleep"])
    if "raise" in entry:
        raise RuntimeError(entry["raise"])
    if "shape" in entry:
        return entry["shape"]
    if "exit" in entry:
        sys.exit(entry["exit"])
    if "fail" in entry and entry.get("rebind"):
        globals()["FAILURE"] = {"reason": entry["fail"]}
        return None
    if "fail" in entry:
        FAILURE["reason"] = entry["fail"]
        return None
    if entry.get("none"):
        return None
    return {key: entry[key] for key in ("verdict", "summary", "findings")}


def run(command, *, cwd, env=None, text=None, timeout=_STATE.get("run_default", 70)):
    _log("run", timeout=timeout)
    return ""


for _name in _STATE.get("missing", []):
    del globals()[_name]
