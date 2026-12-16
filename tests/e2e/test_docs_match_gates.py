"""README.md and AGENTS.md say what the gates do. The code is asked first, and the text is held against it:
the order `pr` works in, which findings block, and which commands need write access."""
import json
import re
from pathlib import Path

import pytest

from cmem_push import judging

ROOT = Path(__file__).resolve().parents[2]
COMMANDS = ("lint", "typecheck", "test", "e2e")


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def steps(doc, heading):
    """The numbered steps under a heading, each on one line."""
    section = re.split(r"^#+ ", read(doc).split(f"\n{heading}", 1)[1], maxsplit=1, flags=re.M)[0]
    return [" ".join(step.split()) for step in re.findall(r"^\d+\. .*(?:\n   .*)*", section, re.M)]


def summary():
    """The README before its first how-to section, on one line."""
    return " ".join(read("README.md").split("\n## Install", 1)[0].split())


@pytest.fixture
def order(run_cli, git_repo, fake_gh):
    """The steps of a real `pr` run that opens a pull request, in the order they ran."""
    commands = {"lint": "true", "typecheck": "true", "test": "sh tests/test_value.sh", "e2e": "true"}
    git_repo.commit(".cmem-push.json", json.dumps({"commands": commands}), "base")
    git_repo.commit("value.txt", "1\n", "base")
    git_repo.commit("tests/test_value.sh", "test -s value.txt\n", "base")  # it shows that the runner works on the base
    git_repo.git("push", "-q", "origin", "main", "main:staging")
    git_repo.git("checkout", "-q", "-b", "feat")
    for name, content in {"value.txt": "2\n", "tests/test_value.sh": "grep -q 2 value.txt\n", "README.md": "2\n"}.items():
        git_repo.commit(name, content, "Set the value")
    fake_gh.rule(r"/collaborators/octo/permission$", {"permission": "write"})
    fake_gh.rule(r"^pr list ", [])
    fake_gh.rule(r"^pr create ", "https://github.com/acme/widget/pull/12\n")
    code, out, err = run_cli("pr", "--repo", git_repo.path, "--json", env={"CMEM_PUSH_ACTOR": "octo"})
    assert code == 0, err
    return list(dict.fromkeys(step["name"].split(":")[0] for step in json.loads(out)["steps"]))


@pytest.mark.parametrize("doc, heading", [("README.md", "### pr\n"), ("AGENTS.md", "### `pr`")])
def test_the_docs_list_the_steps_of_pr_in_the_order_they_run(order, doc, heading):
    said = {"gate": r"^\d+\. (?:Run the )?diff gates", "red-first": r"^\d+\. (?:Run the )?red-first proof",
            "open": r"^\d+\. Push\b", **{name: f"`{name}`" for name in COMMANDS}}
    listed = steps(doc, heading)
    places = {}
    for name in order:
        found = [(at, hit.start()) for at, step in enumerate(listed) if (hit := re.search(said[name], step, re.I))]
        assert found, f"{doc} does not name the step {name}"
        places[name] = found[0]
    assert sorted(places, key=places.get) == order


def test_the_readme_says_which_findings_block_as_the_review_decides_it():
    blocks = {state: judging.Item("blocking", "x", state=state).blocks
              for state in (judging.CONFIRMED, judging.DISPUTED, judging.UNPROVEN)}
    for state, stops in blocks.items():
        row = next(line for line in read("README.md").splitlines() if line.startswith(f"| `{state}` |"))
        assert ("The finding blocks" in row) is stops and ("does not block" in row) is not stops, row
    assert blocks[judging.UNPROVEN] and "so does one whose proof could not be made" in summary()
    assert not re.search(r"proven[^.]*before it blocks", summary()), "an unproven finding blocks too"


def test_the_summary_names_each_command_that_stops_without_write_access():
    """In advisory mode these do nothing at all, so "they judge and report" is not true of them."""
    sources = (ROOT / "src" / "cmem_push" / "commands").glob("*.py")
    needs = {name for path in sources if path.name != "install.py"  # it sets this machine up, and judges nothing
             for name in re.findall(r'require_full\(.*"(.+)"\)', path.read_text(encoding="utf-8"))}
    assert needs, "no command was found, so this test is checking nothing"
    assert [name for name in sorted(needs) if f"`{name}`" not in summary().split("advisory mode", 1)[1]] == []
