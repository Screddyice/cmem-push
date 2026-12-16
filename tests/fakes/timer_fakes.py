"""A stand-in for launchctl, so no test can put a schedule on the machine it runs on.

    from fakes.timer_fakes import timers  # noqa: F401

timers (autouse once imported)
    Points CMEM_PUSH_LAUNCHCTL at a script that keeps what is loaded in a file, and makes schedule.system() answer "darwin". timers.on("win32") changes that. timers.loaded() lists
    what is loaded, timers.calls() every call, and timers.fail("bootstrap", "why") makes one fail.
"""
import json
import sys

import pytest

from fakes.install_fakes import only_sandbox_agents  # noqa: F401

SCRIPT = '''#!{python}
import json, plistlib, sys
from pathlib import Path
STATE = Path({state!r})
data, argv = json.loads(STATE.read_text()), sys.argv[1:]
data["calls"].append(argv)
words = [word for word in argv if not word.startswith("-")]
verb, rest, code, said = words[0], words[1:], 0, ""
if verb in data["fail"]:
    code, said = 5, data["fail"][verb]
elif verb == "bootstrap":
    label = plistlib.loads(Path(rest[1]).read_bytes())["Label"]
    code, said = (5, "already loaded") if label in data["loaded"] else (0, "")
    data["loaded"] += [] if code else [label]
elif verb in ("bootout", "print"):
    name = rest[0].split("/")[-1]
    code = 0 if name in data["loaded"] else 113
    if verb == "bootout" and not code:
        data["loaded"].remove(name)
STATE.write_text(json.dumps(data))
print(said, file=sys.stderr)
sys.exit(code)
'''


class Timers:
    def __init__(self, folder, monkeypatch):
        self.state, self.patch = folder / "timers.json", monkeypatch
        self.state.write_text(json.dumps({"loaded": [], "calls": [], "fail": {}}))
        script = folder / "timer-tool"
        script.write_text(SCRIPT.format(python=sys.executable, state=str(self.state)))
        script.chmod(0o755)
        monkeypatch.setenv("CMEM_PUSH_LAUNCHCTL", str(script))

    def on(self, system):
        from cmem_push import schedule
        self.patch.setattr(schedule, "system", lambda: system)

    def _read(self):
        return json.loads(self.state.read_text())

    def loaded(self):
        return self._read()["loaded"]

    def calls(self):
        return self._read()["calls"]

    def fail(self, verb, why=None):
        data = self._read()
        data["fail"] = {verb: why} if why else {}
        self.state.write_text(json.dumps(data))


@pytest.fixture(autouse=True)
def timers(only_sandbox_agents, tmp_path_factory, monkeypatch):  # noqa: F811
    fake = Timers(tmp_path_factory.mktemp("timers"), monkeypatch)
    fake.on("darwin")
    return fake
