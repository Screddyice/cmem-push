"""A copy of the tool whose `resolve` and `review` only write down how they were called.

    from fakes.hourly_fakes import tool  # noqa: F401

tool
    tool.run(*extra, env=None) runs one hourly run on git_repo, the way the system would start it, and
    returns (code, output). tool.calls() lists the commands it started, each {"argv", "env"}.
    tool.answer("review", code=3, sleep=60) sets how a command ends; tool.remove("resolve") makes a
    build without it. tool.start() starts a run and leaves it going.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
COMMAND = '''
import json, os, sys, time
from pathlib import Path
NOTES = Path({notes!r})


def register(subparsers):
    parser = subparsers.add_parser("{name}")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--pr", type=int)
    parser.set_defaults(func=run)


def run(args):
    env = {{name: os.environ.get(name) for name in ("CMEM_PUSH_SCHEDULED", "LLMJURY_CROSS_REVIEW")}}
    with open(NOTES / "calls", "a") as out:
        out.write(json.dumps({{"argv": sys.argv[1:], "env": env}}) + "\\n")
    answer = json.loads((NOTES / "{name}.json").read_text())
    (NOTES / "{name}.pid").write_text(str(os.getpid()))
    time.sleep(answer["sleep"])
    return answer["code"]
'''


class Tool:
    def __init__(self, repo, folder):
        self.repo, self.folder, self.notes = repo, folder, folder / "notes"
        shutil.copytree(SRC / "cmem_push", folder / "src" / "cmem_push", ignore=shutil.ignore_patterns("__pycache__"))
        self.notes.mkdir()
        for name in ("resolve", "review"):
            self.file(name).write_text(COMMAND.format(name=name, notes=str(self.notes)))
            self.answer(name)

    def file(self, name) -> Path:
        return self.folder / "src" / "cmem_push" / "commands" / f"{name}.py"

    def remove(self, name):
        self.file(name).unlink()

    def answer(self, name, code=0, sleep=0):
        (self.notes / f"{name}.json").write_text(json.dumps({"code": code, "sleep": sleep}))

    def calls(self):
        log = self.notes / "calls"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def ran(self):
        return [call["argv"] for call in self.calls()]

    def start(self, *extra, env=None):
        slug = [] if "--slug" in extra else ["--slug", self.repo.slug]
        return subprocess.Popen([sys.executable, "-P", "-m", "cmem_push.hourly", "--repo", str(self.repo.path), *slug,
                                 *extra], env={**os.environ, "PYTHONPATH": str(self.folder / "src"), **(env or {})},
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)

    def run(self, *extra, env=None):
        started = self.start(*extra, env=env)
        said, _ = started.communicate(timeout=120)
        return started.returncode, said


@pytest.fixture
def tool(git_repo, tmp_path):
    return Tool(git_repo, tmp_path / "tool")
