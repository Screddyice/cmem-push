"""Stand-ins for launchctl and systemctl, so no test can put a schedule on the machine it runs on.

    from fakes.timer_fakes import timers  # noqa: F401

timers (autouse once imported)
    Points CMEM_PUSH_LAUNCHCTL and CMEM_PUSH_SYSTEMCTL at scripts that keep what is loaded in a file,
    and makes schedule.system() answer "darwin". timers.on("linux") changes that. timers.loaded() lists
    what is loaded, timers.calls() every call, and timers.fail("bootstrap", "why") makes one fail.
    As the real ones do, each refuses a command it does not have, and finds only this user's own jobs:
    launchctl in gui/<uid>, systemctl with --user. enable and disable start and stop only with --now.
"""
import json
import sys

import pytest

from fakes.install_fakes import only_sandbox_agents  # noqa: F401

SCRIPT = '''#!{python}
import json, os, plistlib, sys
from pathlib import Path
STATE = Path({state!r})
data, argv = json.loads(STATE.read_text()), sys.argv[1:]
data["calls"].append(argv)
words = [word for word in argv if not word.startswith("-")]
verb, rest, code, said = words[0], words[1:], 0, ""
mac, now = Path(sys.argv[0]).name == "launchctl", "--now" in argv
domain, target = f"gui/{{os.getuid()}}", rest[0] if rest else ""
where, _, name = target.rpartition("/")
unit = (Path.home() / ".config/systemd/user" / target).is_file()
if verb in data["fail"]:
    code, said = 1 if verb == "stop" else 5, data["fail"][verb]  # 5 from stop means the unit is not loaded
elif verb not in (("bootstrap", "bootout", "print") if mac else ("daemon-reload", "enable", "disable", "is-active", "stop")):
    code, said = 1, "Unrecognized subcommand: " + verb
elif verb == "bootstrap" and target != domain:
    code, said = 125, "Domain does not support specified action"
elif verb == "bootstrap":
    label = plistlib.loads(Path(rest[1]).read_bytes())["Label"]
    code, said = (5, "already loaded") if label in data["loaded"] else (0, "")
    data["loaded"] += [] if code else [label]
elif mac:
    code = 64 if not where else 112 if where not in (domain, "system") else 113
    if where == domain and name in data["loaded"]:
        code = 0
        data["loaded"] = [label for label in data["loaded"] if verb == "print" or label != name]
elif "--user" not in argv:  # the machine's own units, where this user's are not found
    code, said = (4, "") if verb == "is-active" else (1, "not a unit of the system")
elif verb == "is-active":
    code = 0 if name in data["loaded"] else 3 if unit else 4
elif verb != "daemon-reload":
    code, said = (0, "") if unit else (5 if verb == "stop" else 1, "no such unit")
    if now and not code:
        data["loaded"] = [label for label in data["loaded"] if label != name] + [name] * (verb == "enable")
STATE.write_text(json.dumps(data))
print(said, file=sys.stderr)
sys.exit(code)
'''


class Timers:
    def __init__(self, folder, monkeypatch):
        self.state, self.patch = folder / "timers.json", monkeypatch
        self.state.write_text(json.dumps({"loaded": [], "calls": [], "fail": {}}))
        for name in ("launchctl", "systemctl"):  # the script goes by the name it was started with
            script = folder / name
            script.write_text(SCRIPT.format(python=sys.executable, state=str(self.state)))
            script.chmod(0o755)
            monkeypatch.setenv(f"CMEM_PUSH_{name.upper()}", str(script))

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
