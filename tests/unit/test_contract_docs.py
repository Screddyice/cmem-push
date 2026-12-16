"""The contract names what exists. The config blocks in README.md and AGENTS.md name every setting the
code has a default for (the top two levels; deeper keys belong to the section that describes them),
and AGENTS.md's layout names every module, so neither can drift from the code."""
import json
import re
from pathlib import Path

import pytest

from cmem_push import cli, config

ROOT = Path(__file__).resolve().parents[2]
BLOCK = re.compile(r"^```json\n(.*?)^```", re.M | re.S)


def documented(text: str) -> dict:
    """Every ```json block merged into one object. A block that is a fragment ("database": {...}) is read
    inside braces."""
    merged = {}
    for block in BLOCK.findall(text):
        try:
            found = json.loads(block)
        except ValueError:
            found = json.loads("{" + block + "}")
        for key, value in found.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = {**merged[key], **value}
            else:
                merged.setdefault(key, value)
    return merged


def keys(tree: dict) -> set[str]:
    return {*tree, *(f"{top}.{inner}" for top, value in tree.items() if isinstance(value, dict) for inner in value)}


@pytest.mark.parametrize("doc", ["README.md", "AGENTS.md"])
def test_every_default_setting_is_in_the_docs_config_blocks(doc):
    missing = keys(config.DEFAULTS) - keys(documented((ROOT / doc).read_text(encoding="utf-8")))
    assert not missing, f"add to a ```json config block in {doc}: {sorted(missing)}"


def test_the_check_reads_fragments_and_merges_sections():
    text = '```json\n{"review": {"a": 1}}\n```\n\n```json\n"review": {"b": 2},\n"x": {}\n```\n'
    assert keys(documented(text)) == {"review", "review.a", "review.b", "x"}


def fenced(text: str, language: str) -> str:
    """The text of every fenced block that opens with ``` and this language ("" for a plain block)."""
    found, inside, kept = [], False, False
    for line in text.splitlines(keepends=True):
        if line.startswith("```"):
            if not inside:
                kept = line.strip() == "```" + language
            inside = not inside
        elif inside and kept:
            found.append(line)
    return "".join(found)


def listed(layout: str) -> set[str]:
    """The modules a layout has entries for, as paths under src/cmem_push. An entry names them in its left
    column ("jev.py, jury.py   ..."), or that column is a folder or a group ("engines/", "review:") and the
    modules are whole items of the list beside it. A name inside a description is a mention, not an entry."""
    entries = []
    for line in filter(str.strip, layout.splitlines()):
        if line.startswith("   ") and entries:  # deeper than any entry: the description goes on
            entries[-1][1] += " " + line.strip()
        else:
            entries.append([*re.split(r"\s{2,}", line.strip(), maxsplit=1), ""][:2])
    names = set()
    for left, right in entries:
        folder = left if left.endswith("/") else ""
        if folder or left.endswith(":"):
            while right != (right := re.sub(r"\([^()]*\)", "", right)):  # what an item does, in brackets
                pass
            left = right
        names |= {folder + item.strip() for item in left.split(",") if re.fullmatch(r"[\w/]+\.py", item.strip())}
    return names


def test_every_module_is_in_the_contracts_layout():
    """commands/ is named as "one module per subcommand", so its modules are left out."""
    layout = fenced((ROOT / "AGENTS.md").read_text(encoding="utf-8"), "")
    src = ROOT / "src" / "cmem_push"
    modules = [path for path in src.rglob("*.py") if not path.name.startswith("__") and path.parent.name != "commands"]
    assert modules, "no module was found, so this test is checking nothing"
    missing = sorted({path.relative_to(src).as_posix() for path in modules} - listed(layout))
    assert not missing, f"give each an entry of its own in AGENTS.md's layout: {missing}"


def test_a_module_counts_as_listed_by_an_entry_never_by_a_mention_in_a_description():
    layout = ("src/cmem_push/\n"
              "  main.py, side.py  starts the run, then helper.py\n"
              "                    and later.py, under its own name\n"
              "  engines/one.py    the first engine\n"
              "  engines/          two.py (through three.py, or not), four.py, made by five.py\n"
              "  review:           first.py (one PR,\n"
              "                    start to finish), second.py\n")
    assert listed(layout) == {"main.py", "side.py", "engines/one.py", "engines/two.py", "engines/four.py",
                              "first.py", "second.py"}


def test_fenced_keeps_only_the_blocks_of_one_language():
    text = "```json\n{}\n```\n\n```\nlayout.py\n```\n```sh\nrun\n```\n"
    assert fenced(text, "") == "layout.py\n" and fenced(text, "json") == "{}\n"


def called_unbuilt(text: str) -> set[str]:
    """Each command named alone in backticks in a clause that ends in "not built yet". `eval triage` is
    one suite of a command, not a command, so it may be called that."""
    clauses = re.findall(r"[^.:;]*\bnot\s+built\s+yet\b", text)
    return {name for clause in clauses for name in re.findall(r"`([a-z]+)`", clause)}


def test_the_readme_calls_no_command_unbuilt_that_the_cli_has():
    text = "`pr` uses it; the others (`review`,\n`stage`) are not built\nyet. `eval triage` is not built yet."
    assert called_unbuilt(text) == {"review", "stage"}
    wrong = called_unbuilt((ROOT / "README.md").read_text(encoding="utf-8")) & set(cli.build_parser().command_names)
    assert not wrong, f"README.md says these are not built yet, and the CLI has them: {sorted(wrong)}"
