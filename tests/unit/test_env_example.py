"""The settings named in the source are named in .env.example, so nobody has to read the source to
learn what can be overridden. The check reads the source as text: it sees a setting whose name is
written out as one quoted string under src/, which is how every setting is read today."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
READ = re.compile(r"""["'](CMEM_PUSH_[A-Z0-9]+(?:_[A-Z0-9]+)*|GITHUB_[A-Z0-9_]+|GH_[A-Z0-9_]+)["']""")


def test_every_setting_the_source_reads_is_named_in_the_example_file():
    named = {line.split("=", 1)[0].strip() for line in (ROOT / ".env.example").read_text().splitlines()
             if line.strip() and not line.startswith("#")}
    read = {name for path in (ROOT / "src").rglob("*.py") for name in READ.findall(path.read_text())}
    assert read, "the pattern found no settings at all, so this test is checking nothing"
    assert not read - named, f"add to .env.example (name only): {sorted(read - named)}"


def test_the_example_file_holds_names_only():
    for line in (ROOT / ".env.example").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            assert re.fullmatch(r"[A-Z][A-Z0-9_]*=", line), f"a name and nothing after the equals sign: {line!r}"
