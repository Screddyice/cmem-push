"""The workflow files: this repo's two schedules and the three templates `init` copies into another repo.

There is no YAML library here (standard library only), so these are checks on the text: the keys a
workflow needs, the schedule the contract states, the command each one runs, and what it may write.
"""
import re

import pytest

from cmem_push import assets

OURS = assets.ROOT / ".github" / "workflows"
TEMPLATES = assets.ROOT / "templates" / "workflows"
SCHEDULED = {"to-staging.yml": ("stage", r"\d{1,2} \* \* \* \*"),  # hourly
             "staging-to-production.yml": ("promote", r"\d{1,2} \d{1,2} \* \* \*")}  # every 24 hours
FILES = [*(OURS / name for name in SCHEDULED), *(TEMPLATES / name for name in SCHEDULED), TEMPLATES / "pr-check.yml"]
PLACEHOLDERS = ("__CMEM_PUSH_REPO__", "__CMEM_PUSH_REF__")
names = pytest.mark.parametrize("path", FILES, ids=lambda path: f"{path.parent.parent.name}/{path.name}")


def code(path) -> list[str]:
    """The lines that are not blank and not a comment."""
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")]


def runs(path) -> list[str]:
    """Every cmem-push command line the workflow runs, with what follows the module name."""
    return re.findall(r"python -P -m cmem_push (.+)", path.read_text(encoding="utf-8"))


def test_the_templates_folder_holds_exactly_the_three_workflows():
    assert sorted(path.name for path in TEMPLATES.iterdir()) == ["pr-check.yml", "staging-to-production.yml",
                                                                "to-staging.yml"]


@names
def test_it_has_the_shape_of_a_workflow(path):
    text, lines = path.read_text(encoding="utf-8"), code(path)
    assert "\t" not in text and text.endswith("\n") and lines[0] == f"name: {path.stem}"
    for key in ("on:", "permissions:", "concurrency:", "jobs:"):
        assert lines.count(key) == 1, f"{path.name} needs one top-level `{key}`"
    assert all((len(line) - len(line.lstrip(" "))) % 2 == 0 for line in lines), "indent by two spaces"
    assert text.count("${{") == text.count("}}") and not re.search(r"\$\{\{[^}]*\n", text)
    assert re.search(r"^    runs-on: \S+$", text, re.M) and re.search(r"^    timeout-minutes: \d+$", text, re.M)
    uses = re.findall(r"^ +(?:- )?uses: (\S+)", text, re.M)
    assert uses and all(re.fullmatch(r"actions/[a-z-]+(/[a-z-]+)?@v\d+", used) for used in uses), uses


@names
def test_it_writes_only_what_its_command_needs_and_never_calls_a_model(path):
    text = path.read_text(encoding="utf-8")
    granted = dict(re.findall(r"^  ([a-z-]+): (read|write)\b", text.split("\npermissions:\n")[1].split("\n\n")[0], re.M))
    assert granted and "write-all" not in text
    assert {command.split()[0] for command in runs(path)} <= {"stage", "promote", "pr"}, "CI never calls a model"
    if path.name == "pr-check.yml":
        assert granted == {"contents": "read", "pull-requests": "read", "statuses": "write"}
    else:
        assert granted["contents"] == granted["statuses"] == "write"
    assert "GH_TOKEN:" in text and not re.search(r"(ghp|github_pat)_\w+", text)
    assert "cancel-in-progress: false" in text or path.name == "pr-check.yml", "a run that merges is never cut off"


@pytest.mark.parametrize("folder", (OURS, TEMPLATES), ids=("ours", "template"))
@pytest.mark.parametrize("name", SCHEDULED)
def test_a_scheduled_workflow_runs_its_command_on_the_contracts_schedule(folder, name):
    command, cron = SCHEDULED[name]
    text = (folder / name).read_text(encoding="utf-8")
    found = re.findall(r'^    - cron: "([^"]+)"', text, re.M)
    assert len(found) == 1 and re.fullmatch(cron, found[0]), found
    minute, hour = (found[0].split() + ["0"])[:2]
    assert 0 < int(minute) < 60 and (hour == "*" or 0 <= int(hour) < 24), "a real time, off the top of the hour"
    assert re.search(r"^  schedule:$", text, re.M) and re.search(r"^  workflow_dispatch:$", text, re.M)
    assert "pull_request" not in "\n".join(code(folder / name))
    assert [ran.split()[0] for ran in runs(folder / name)] == [command] * len(runs(folder / name)) and runs(folder / name)
    assert "fetch-depth: 0" in text, "stage and promote need the branches and their history"


@pytest.mark.parametrize("folder", (OURS, TEMPLATES), ids=("ours", "template"))
def test_a_run_started_by_hand_promotes_as_manual_and_the_schedule_does_not(folder):
    text = (folder / "staging-to-production.yml").read_text(encoding="utf-8")
    assert sorted(runs(folder / "staging-to-production.yml")) == ["promote", "promote --manual"]
    assert re.search(r'if \[ "\$EVENT" = "workflow_dispatch" \]; then\n\s+python -P -m cmem_push promote --manual\n', text)
    assert "EVENT: ${{ github.event_name }}" in text
    assert runs(folder / "to-staging.yml") == ["stage"]


def test_the_pull_request_check_reacts_to_the_pull_request_and_has_no_schedule():
    text = "\n".join(code(TEMPLATES / "pr-check.yml"))
    assert re.search(r"^  pull_request:$", text, re.M) and "schedule" not in text and "cron" not in text
    assert "pull_request_target" not in text, "a fork's code must never run with a token that can write"
    assert runs(TEMPLATES / "pr-check.yml") == ['pr --check --base "$BASE" --head "$HEAD"']
    assert "BASE: ${{ github.base_ref }}" in text and "HEAD: ${{ github.event.pull_request.head.sha }}" in text
    assert "persist-credentials: false" in text


@pytest.mark.parametrize("name", [*SCHEDULED, "pr-check.yml"])
def test_a_template_gets_the_tool_from_placeholders_that_init_fills_in(name):
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    for placeholder in PLACEHOLDERS:
        assert text.count(placeholder) == 1, f"{name} needs {placeholder} once"
    assert "PYTHONPATH: ${{ github.workspace }}/.cmem-push-tool/src" in text
    assert ".cmem-push-tool/" in text.split("info/exclude")[0], "the tool's folder must not show up as a change"


@pytest.mark.parametrize("name", SCHEDULED)
def test_this_repos_own_workflows_run_the_code_they_checked_out(name):
    text = (OURS / name).read_text(encoding="utf-8")
    assert "PYTHONPATH: src" in text and not any(placeholder in text for placeholder in PLACEHOLDERS)
    assert ".cmem-push-tool" not in text


TOOL_TOKEN = "${{ secrets.CMEM_PUSH_TOKEN || github.token }}"


def _step(text, name) -> str:
    """The text of the step with this name, up to the next step."""
    return text.split(f"- name: {name}\n", 1)[1].split("\n      - ", 1)[0]


@pytest.mark.parametrize("name", [*SCHEDULED, "pr-check.yml"])
def test_every_template_fetches_the_tool_with_the_same_token_rule(name):
    """A private tool repo needs CMEM_PUSH_TOKEN to be fetched; the workflow's own token is only the fallback."""
    fetch = _step((TEMPLATES / name).read_text(encoding="utf-8"), "Get cmem-push")
    assert f"token: {TOOL_TOKEN}" in fetch and "persist-credentials: false" in fetch
    assert {line.strip() for line in fetch.splitlines() if line.strip().startswith("token:")} == {f"token: {TOOL_TOKEN}"}


HOME = "${{ runner.temp }}/cmem-push"
LEDGER_KEY = "cmem-push-ledger-${{ github.run_id }}-${{ github.run_attempt }}"


@pytest.mark.parametrize("folder", (OURS, TEMPLATES), ids=("ours", "template"))
@pytest.mark.parametrize("name", SCHEDULED)
def test_the_ledger_is_kept_between_runs_in_the_actions_cache(folder, name):
    """stage and promote read earlier runs (an incident, an unfinished deploy), so the ledger is restored
    first and saved last, also after a failure. Both workflows share one key prefix: promote reads what
    stage recorded. A plain miss (the first run, an evicted cache) is said and the run goes on. A restore
    that errored stops the job before the command runs and saves nothing: an empty ledger saved under a
    newer key would be the one every later run restores, and the incident in the older one would be lost."""
    text = (folder / name).read_text(encoding="utf-8")
    steps = re.findall(r"^      - (?:name: (.+)|uses: (\S+))$", text, re.M)
    order = [named or used for named, used in steps]
    restore, stop, empty, save = ("Restore the ledger", "Stop when the ledger could not be restored",
                                  "Say when the ledger started empty", "Save the ledger")
    command = next(step for step in order if step.startswith(("Land ready", "Promote staging")))
    assert (order.index(restore) < order.index(stop) < order.index(empty) < order.index(command)
            < order.index(save) == len(order) - 1)
    got = _step(text, restore)
    assert "uses: actions/cache/restore@v4" in got and "id: ledger" in got and "continue-on-error: true" in got
    assert f"path: {HOME}" in got and f"key: {LEDGER_KEY}" in got and "restore-keys: cmem-push-ledger-" in got
    halted = _step(text, stop)
    assert "if: steps.ledger.outcome == 'failure'" in halted and "::error" in halted and "exit 1" in halted
    said = _step(text, empty)
    assert "if: steps.ledger.outcome == 'success' && steps.ledger.outputs.cache-matched-key == ''" in said
    assert "::warning" in said and "started empty" in said and "GITHUB_STEP_SUMMARY" in said
    assert "if:" not in _step(text, command), "the command runs only when every step before it passed"
    kept = _step(text, save)
    assert "uses: actions/cache/save@v4" in kept and "continue-on-error: true" in kept
    assert "if: always() && steps.ledger.outcome == 'success'" in kept, "a failed restore saves no empty ledger"
    assert f"path: {HOME}" in kept and f"key: {LEDGER_KEY}" in kept
    assert f"CMEM_PUSH_HOME: {HOME}" in _step(text, command), "the folder saved is the one the command wrote"


LEDGER_GROUP = "cmem-push-ledger"


def _concurrency(text) -> str:
    """The top-level concurrency block, without its comments."""
    block = text.split("\nconcurrency:\n", 1)[1].split("\n\n", 1)[0]
    return "\n".join(line.split("#", 1)[0].rstrip() for line in block.splitlines())


@pytest.mark.parametrize("folder", (OURS, TEMPLATES), ids=("ours", "template"))
def test_the_two_scheduled_workflows_never_run_at_once_so_neither_loses_the_others_ledger(folder):
    """Each run restores the newest ledger and saves its own copy last. Two runs at once would both
    restore the same ledger and the one that saved last would drop the other's rows, an open incident or
    an unfinished deploy among them. One shared group makes the second wait; it is never cancelled."""
    blocks = {name: _concurrency((folder / name).read_text(encoding="utf-8")) for name in SCHEDULED}
    for name, block in blocks.items():
        assert f"  group: {LEDGER_GROUP}" in block.splitlines(), f"{name} must share the ledger's group"
        assert "  cancel-in-progress: false" in block.splitlines(), f"{name} must wait, never cancel"
    assert len(set(blocks.values())) == 1, blocks


def test_this_repo_runs_its_ci_on_github_hosted_runners_and_has_no_self_hosted_pipeline():
    """The owner's decision for this repo (AGENTS.md): GitHub's own runners, no Crow pipeline."""
    workflows = sorted(OURS.glob("*.yml"))
    labels = [line.split(":", 1)[1].strip() for path in workflows
              for line in path.read_text(encoding="utf-8").splitlines() if line.strip().startswith("runs-on:")]
    assert len(labels) >= len(workflows) >= 3
    assert all(re.fullmatch(r"ubuntu-[a-z0-9.]+", label) for label in labels), labels
    assert not (assets.ROOT / ".woodpecker.yaml").exists() and not (assets.ROOT / ".woodpecker").exists()
