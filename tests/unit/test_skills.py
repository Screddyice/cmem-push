"""Every skill is a folder with a SKILL.md an agent can load: who it is, the command it runs, what each exit code means."""
import re

import pytest

from cmem_push import assets

SKILLS = assets.ROOT / "skills"
COMMANDS = ("pr", "review", "stage", "preflight", "promote", "triage", "resolve", "eval", "bench", "policy",
            "install", "init", "status", "doctor")  # every subcommand AGENTS.md names
CONTRACT = set(COMMANDS)
UMBRELLA = "cmem-push"
EXPECTED = sorted([*(f"cmem-{command}" for command in COMMANDS), UMBRELLA])
PATH = ("triage", "resolve", "review", "stage", "preflight", "promote")  # the order /cmem-push runs them in
STOPS = re.compile(r"\b(ask|check with|confirm with|wait for) (the |a |your )?(user|person|human|owner|maintainer)", re.I)


def read(name: str) -> tuple[dict, str]:
    """The front matter as a dict and the text below it."""
    text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{name} does not start with front matter"
    head, body = text[4:].split("\n---\n", 1)
    return dict(line.split(": ", 1) for line in head.splitlines()), body


def commands_run(body: str) -> list[str]:
    """The cmem-push lines inside the skill's code blocks, in order."""
    blocks = re.findall(r"```sh\n(.*?)```", body, re.S)
    return [line.strip() for block in blocks for line in block.splitlines() if line.strip().startswith("cmem-push ")]


def test_there_is_one_skill_per_command_and_the_umbrella():
    assert sorted(path.name for path in SKILLS.iterdir() if not path.name.startswith(".")) == EXPECTED


@pytest.mark.parametrize("name", EXPECTED)
def test_the_front_matter_names_the_skill_and_says_when_to_use_it(name):
    meta, body = read(name)
    assert set(meta) == {"name", "description"} and meta["name"] == name
    assert 60 <= len(meta["description"]) <= 320 and "Use " in meta["description"]
    assert body.lstrip().startswith(f"# {name}\n")


@pytest.mark.parametrize("command", COMMANDS)
def test_a_command_skill_runs_its_own_command(command):
    _, body = read(f"cmem-{command}")
    assert any(re.match(rf"cmem-push {command}\b", line) for line in commands_run(body))


@pytest.mark.parametrize("name", EXPECTED)
def test_it_says_what_each_exit_code_means(name):
    _, body = read(name)
    codes = body.split("\n## Exit codes\n", 1)[1]
    for code in range(4):
        assert re.search(rf"^- {code}: \S", codes, re.M), f"{name} does not say what exit {code} means"


@pytest.mark.parametrize("name", EXPECTED)
def test_it_is_short_and_names_only_commands_and_skills_that_exist(name):
    _, body = read(name)
    assert len(body.encode()) <= 2400 and max(map(len, body.splitlines())) <= 100
    assert set(re.findall(r"cmem-push ([a-z]+)", body)) <= CONTRACT
    assert {f"cmem-{found}" for found in re.findall(r"/cmem-([a-z]+)", body)} <= set(EXPECTED)


@pytest.mark.parametrize("name", EXPECTED)
def test_no_skill_tells_the_agent_to_stop_and_ask_someone(name):
    """Review has to run on its own: every outcome names the next step, and none of them is a question."""
    _, body = read(name)
    assert not STOPS.search(body), STOPS.search(body)
    for code in (1, 3):  # the two outcomes an agent could get stuck on
        line = re.search(rf"^- {code}: (.+(?:\n  .+)*)", body, re.M).group(1)
        assert "not used" in line or "`" in line or "again" in line, f"{name}: exit {code} names no next step"


def test_the_umbrella_runs_the_path_in_the_contracts_order():
    _, body = read(UMBRELLA)
    ran = [line.split()[1] for line in commands_run(body)]
    assert [command for command in ran if command in PATH] == list(PATH)
    assert ran.index("pr") < ran.index("review"), "your own change starts with pr and goes straight to review"


def test_the_umbrella_points_at_every_other_skill():
    _, body = read(UMBRELLA)
    assert {f"cmem-{found}" for found in re.findall(r"/cmem-([a-z]+)", body)} == set(EXPECTED) - {UMBRELLA}
