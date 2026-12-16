"""The workflow files: this repo's two schedules and the three templates `init` copies into another repo.

There is no YAML library here (standard library only), so these are checks on the text: the keys a
workflow needs, the schedule the contract states, the command each one runs, and what it may write.
"""
import os
import re
import subprocess
import textwrap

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
    assert re.search(r"^    runs-on: \S+$", text, re.M)
    jobs = re.findall(r"^  [\w-]+:$", text.split("\njobs:\n", 1)[1], re.M)
    assert jobs and len(re.findall(r"^    timeout-minutes: \d+$", text, re.M)) == len(jobs), "each job has its own limit"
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
        assert granted["actions"] == ("write" if path.name == "to-staging.yml" else "read"), "only stage starts CI"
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


RESTORE, STOP, EMPTY = ("Restore the ledger", "Stop when the ledger could not be restored",
                        "Say when the ledger started empty")
SAVE, LOOK, UNSAVED = "Save the ledger", "Look up the saved ledger", "Fail the run when the ledger was not saved"
KEPT = "always() && steps.ledger.outcome == 'success' && steps.empty.outcome != 'failure'"
scheduled = [pytest.param(folder / name, id=f"{kind}/{name}") for kind, folder in (("ours", OURS), ("template", TEMPLATES))
             for name in SCHEDULED]


@pytest.mark.parametrize("path", scheduled)
def test_the_ledger_is_kept_between_runs_in_the_actions_cache(path):
    """stage and promote read earlier runs (an incident, an unfinished deploy), so the ledger is restored
    first and saved after the command, also after a failure. Both workflows share one key prefix: promote
    reads what stage recorded. A plain miss (the first run, an evicted cache) is said and the run goes on.
    A restore that errored stops the job before the command runs and saves nothing: an empty ledger saved
    under a newer key would be the one every later run restores, and the incident in the older one lost."""
    text = path.read_text(encoding="utf-8")
    steps = re.findall(r"^      - (?:name: (.+)|uses: (\S+))$", text, re.M)
    order = [named or used for named, used in steps]
    command = next(step for step in order if step.startswith(("Land ready", "Promote staging")))
    assert order.index(RESTORE) < order.index(STOP) < order.index(EMPTY) < order.index(command)
    assert order[order.index(command) + 1:] == [SAVE, LOOK, UNSAVED]
    got = _step(text, RESTORE)
    assert "uses: actions/cache/restore@v4" in got and "id: ledger" in got and "continue-on-error: true" in got
    assert f"path: {HOME}" in got and f"key: {LEDGER_KEY}" in got and "restore-keys: cmem-push-ledger-" in got
    halted = _step(text, STOP)
    assert "if: steps.ledger.outcome == 'failure'" in halted and "::error" in halted and "exit 1" in halted
    said = _step(text, EMPTY)
    assert "if: steps.ledger.outcome == 'success' && steps.ledger.outputs.cache-matched-key == ''" in said
    assert "id: empty" in said
    assert "if:" not in _step(text, command), "the command runs only when every step before it passed"
    kept = _step(text, SAVE)
    assert "uses: actions/cache/save@v4" in kept and f"if: {KEPT}" in kept, "a failed restore saves no empty ledger"
    assert f"path: {HOME}" in kept and f"key: {LEDGER_KEY}" in kept
    assert f"CMEM_PUSH_HOME: {HOME}" in _step(text, command), "the folder saved is the one the command wrote"


@pytest.mark.parametrize("path", scheduled)
def test_a_ledger_that_was_not_saved_turns_the_run_red(path):
    """The next run would restore an older ledger and never know. actions/cache/save only warns and exits 0
    when its upload fails, so its own result proves nothing: the copy is looked up under this run's exact key."""
    text = path.read_text(encoding="utf-8")
    look, fail = _step(text, LOOK), _step(text, UNSAVED)
    assert "uses: actions/cache/restore@v4" in look and "id: saved" in look and "lookup-only: true" in look
    assert f"path: {HOME}" in look and f"key: {LEDGER_KEY}" in look and "restore-keys" not in look, "this run's copy only"
    assert f"if: {KEPT}" in look, "also after a failed command"
    assert f"if: {KEPT} && steps.saved.outputs.cache-matched-key != format(" in fail
    prefix, _, _ = LEDGER_KEY.partition("${{")
    assert f"format('{prefix}{{0}}-{{1}}', github.run_id, github.run_attempt)" in fail, "the key it was saved under"
    for step in (_step(text, SAVE), look, fail):
        assert "continue-on-error" not in step, "nothing here may be swallowed"


def _run_step(path, name, tmp_path, **env):
    """Run a step's script the way GitHub does (bash -e) with the fake gh on the PATH. Returns (code, output, summary)."""
    script = textwrap.dedent(_step(path.read_text(encoding="utf-8"), name).split("run: |\n", 1)[1])
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "gh").symlink_to(os.environ["CMEM_PUSH_GH"])
    (tmp_path / "step.sh").write_text(script)
    summary = tmp_path / "summary"
    ran = subprocess.run(["bash", "-e", str(tmp_path / "step.sh")], capture_output=True, text=True, timeout=60, env={
        **os.environ, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}", "GITHUB_STEP_SUMMARY": str(summary),
        "GITHUB_REPOSITORY": "acme/widget", "GITHUB_REF": "refs/heads/main", **env})
    return ran.returncode, ran.stdout, summary.read_text() if summary.exists() else ""


@pytest.mark.parametrize("path", scheduled)
def test_the_unsaved_ledger_is_named_in_the_log_and_the_summary(path, tmp_path):
    code, out, summary = _run_step(path, UNSAVED, tmp_path)
    assert code == 1 and out.startswith("::error title=cmem-push ledger::") and "was not saved" in out
    assert "was not saved" in summary


@pytest.mark.parametrize("path", scheduled)
def test_an_empty_start_goes_on_only_when_github_has_no_saved_ledger(path, tmp_path, fake_gh):
    """The restore step reports a failed download as a plain miss, so GitHub is asked what it has."""
    fake_gh.rule(r"^api repos/acme/widget/actions/caches\?key=cmem-push-ledger-&ref=refs/heads/main ", stdout="0")
    code, out, summary = _run_step(path, EMPTY, tmp_path)
    assert code == 0 and "::warning" in out and "started empty" in out and "started empty" in summary


@pytest.mark.parametrize("answer", ({"stdout": "3"}, {"stderr": "HTTP 403", "code": 1}, {"stdout": ""}),
                         ids=("a ledger is there", "gh failed", "no answer"))
@pytest.mark.parametrize("path", scheduled)
def test_an_empty_start_stops_when_a_saved_ledger_was_missed_or_nobody_can_tell(path, answer, tmp_path, fake_gh):
    fake_gh.rule("actions/caches", **answer)
    code, out, summary = _run_step(path, EMPTY, tmp_path)
    assert code == 1 and "::error" in out and "could not be restored" in out and "could not be restored" in summary
    assert "started empty" not in out


@pytest.mark.parametrize("path", scheduled)
def test_the_question_about_saved_ledgers_is_asked_with_a_token_that_may_ask_it(path):
    """The workflow's own token, with actions: read. A CMEM_PUSH_TOKEN need not have that permission."""
    text = path.read_text(encoding="utf-8")
    assert re.search(r"^  actions: (read|write)\b", text.split("\npermissions:\n")[1].split("\n\n")[0], re.M)
    assert "GH_TOKEN: ${{ github.token }}" in _step(text, EMPTY)


def test_this_repos_stage_run_can_run_the_test_command_of_a_trial_merge():
    """stage runs commands.test on the merged files when a pull request is behind staging. This repo's is
    pytest, which a fresh runner does not have: without it no pull request that is behind could land."""
    text = (OURS / "to-staging.yml").read_text(encoding="utf-8")
    assert "python3 -m pytest" in (assets.ROOT / ".cmem-push.json").read_text(encoding="utf-8")
    assert 0 < text.find('python -m pip install "pytest>=8"') < text.index("python -P -m cmem_push stage")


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


@pytest.mark.parametrize("folder", (OURS, TEMPLATES), ids=("ours", "template"))
def test_the_hourly_job_has_room_for_several_test_runs_and_still_ends_within_the_hour(folder):
    """This repo's whole suite takes 7 to 10 minutes in one go, and stage runs it once for every pull
    request that is behind staging. GitHub keeps one waiting run per group: a job longer than the hour
    would have the next hourly run take the place of a waiting promotion."""
    limit = int(re.search(r"^    timeout-minutes: (\d+)$", (folder / "to-staging.yml").read_text(encoding="utf-8"), re.M)[1])
    assert 45 <= limit < 60


def test_this_repo_runs_its_ci_on_github_hosted_runners_and_has_no_self_hosted_pipeline():
    """The owner's decision for this repo (AGENTS.md): GitHub's own runners, no Crow pipeline."""
    workflows = sorted(OURS.glob("*.yml"))
    labels = [line.split(":", 1)[1].strip() for path in workflows
              for line in path.read_text(encoding="utf-8").splitlines() if line.strip().startswith("runs-on:")]
    assert len(labels) >= len(workflows) >= 3
    assert all(re.fullmatch(r"ubuntu-[a-z0-9.]+", label) for label in labels), labels
    assert not (assets.ROOT / ".woodpecker.yaml").exists() and not (assets.ROOT / ".woodpecker").exists()
