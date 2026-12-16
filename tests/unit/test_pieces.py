import random
from collections import Counter

import pytest

from cmem_push import CmemError, paths, pieces


def test_a_source_file_travels_with_its_tests_by_name():
    names = ["README.md", "src/app/foo.py", "src/app/util.py", "tests/e2e/test_foo.py", "tests/unit/test_foo.py",
             "tests/unit/test_other.py", "web/bar.spec.tsx", "web/bar.ts", "web/baz.test.js", "web/baz.js",
             "pkg/conn.go", "pkg/conn_test.go", "java/FooTest.java", "java/Foo.java", "tests/conftest.py"]
    assert pieces.units(names) == [
        ["README.md"], ["java/Foo.java", "java/FooTest.java"], ["pkg/conn.go", "pkg/conn_test.go"],
        ["src/app/foo.py", "tests/e2e/test_foo.py", "tests/unit/test_foo.py"], ["src/app/util.py"],
        ["tests/conftest.py"], ["tests/unit/test_other.py"],  # a test with no changed source is on its own
        ["web/bar.spec.tsx", "web/bar.ts"], ["web/baz.js", "web/baz.test.js"]]


def test_a_test_goes_with_the_source_in_the_matching_folder_and_language():
    names = ["src/a/foo.py", "src/b/foo.py", "src/b/foo.ts", "tests/b/test_foo.py"]
    assert pieces.units(names) == [["src/a/foo.py"], ["src/b/foo.py", "tests/b/test_foo.py"], ["src/b/foo.ts"]]


def test_pairs_join_everything_their_globs_match_and_chain_with_name_pairs():
    names = ["docs/guide.md", "migrations/0002_x.sql", "src/db/store.py", "src/other.py", "tests/test_store.py"]
    assert pieces.units(names, pairs=[["migrations/**", "src/db/**"]]) == [
        ["docs/guide.md"], ["migrations/0002_x.sql", "src/db/store.py", "tests/test_store.py"], ["src/other.py"]]
    assert pieces.units(names, pairs=[{"source": "src/other.py", "with": ["docs/**"], "why": "docs"}])[0] == [
        "docs/guide.md", "src/other.py"]
    assert pieces.units(["b", "a", "b"]) == [["a"], ["b"]]


@pytest.mark.parametrize("pairs", [["migrations/**"], [[""]], [7], "x"])
def test_a_broken_pair_is_a_config_error(pairs):
    with pytest.raises(CmemError) as caught:
        pieces.units(["a.py"], pairs=pairs)
    assert caught.value.exit_code == 2 and "split.pairs" in str(caught.value)


def _reader(files):
    return lambda name: files.get(name)


def test_order_puts_a_file_after_what_it_imports():
    files = {
        "src/pkg/cli.py": "from . import core\nfrom pkg.util import helper\nimport os\n",
        "src/pkg/core.py": "import pkg.util\n",
        "src/pkg/util.py": "import json\n",
        "tests/test_cli.py": "def test():\n    from pkg import cli\n",
        "web/app.ts": "import { api } from './lib/api'\nimport React from 'react'\n",
        "web/a.ts": "import type { T } from '@/zlib/types'\nexport * from \"./b\"\n",
        "web/b.tsx": "export const b = 1\n",
        "web/lib/api.ts": "const store = require('../store/index.js')\n",
        "web/zlib/types.ts": "export type T = 1\n",
        "web/store/index.ts": "export default {}\n",
        "notes.md": "import nothing\n",
    }
    units = pieces.units(list(files))
    found = pieces.order(units, _reader(files))
    assert found["sure"] and found["notes"] == []
    flat = [name for unit in found["units"] for name in unit]
    assert sorted(flat) == sorted(files)
    for early, late in [("src/pkg/util.py", "src/pkg/core.py"), ("src/pkg/core.py", "src/pkg/cli.py"),
                        ("web/lib/api.ts", "web/app.ts"), ("web/store/index.ts", "web/lib/api.ts"),
                        ("web/zlib/types.ts", "web/a.ts"), ("web/b.tsx", "web/a.ts")]:
        assert flat.index(early) < flat.index(late), (early, late)
    assert flat[0] == "notes.md"  # nothing forces a move, so path order stays


def test_order_keeps_path_order_and_says_so_on_a_cycle():
    files = {"a.py": "import b\n", "b.py": "import a\n", "c.py": "import a\n", "0.py": "x = 1\n"}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"] == [["0.py"], ["a.py"], ["b.py"], ["c.py"]]
    assert not found["sure"] and "cycle" in found["notes"][0] and "a.py" in found["notes"][0]
    assert found["cycles"] == [["a.py", "b.py"]]


def test_a_unit_that_only_waits_on_a_cycle_still_comes_after_it():
    files = {"a_main.py": "import m\n", "m.py": "import z\n", "z.py": "import m\n"}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"] == [["m.py"], ["a_main.py"], ["z.py"]] and found["cycles"] == [["m.py", "z.py"]]


def test_order_says_so_when_it_cannot_read_the_imports():
    def reader(name):
        if name == "gone.py":
            return None  # deleted in this change: nothing to read, and nothing wrong
        if name == "locked.py":
            raise OSError("permission denied")
        return {"bad.py": "def broken(:\n", "ok.py": "import bad\n", "main.go": "package main\n"}[name]
    found = pieces.order([["bad.py"], ["gone.py"], ["locked.py"], ["main.go"], ["ok.py"]], reader)
    assert not found["sure"]
    assert [unit[0] for unit in found["units"]] == ["bad.py", "gone.py", "locked.py", "main.go", "ok.py"]
    text = "\n".join(found["notes"])
    assert "bad.py" in text and "locked.py" in text and ".go" in text and "gone.py" not in text


def test_order_does_not_guess_between_two_files_an_import_could_mean():
    files = {"one/util.py": "", "two/util.py": "", "main.py": "import util\n"}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert not found["sure"] and "util" in found["notes"][0]


def test_order_of_one_unit_or_of_files_with_no_imports_is_sure():
    assert pieces.order([["main.go", "main_test.go"]], _reader({}))["sure"]
    assert pieces.order([["a.md"], ["b.json"]], _reader({})) == {
        "units": [["a.md"], ["b.json"]], "sure": True, "notes": [], "cycles": []}


def test_pack_fills_parts_in_order_and_flags_a_unit_that_is_too_big():
    units = [["a.py", "test_a.py"], ["b.py"], ["big.py"], ["c.py"], ["package-lock.json"], ["d.py"]]
    sizes = {"a.py": 300, "test_a.py": 300, "b.py": 300, "big.py": 5000, "c.py": 900, "d.py": 200}
    parts = pieces.pack(units, sizes, limit_bytes=1000, limit_files=3)
    assert [(part["files"], part["bytes"], part["count"], part["over"]) for part in parts] == [
        (["a.py", "test_a.py", "b.py"], 900, 3, False),
        (["big.py"], 5000, 1, True),
        (["c.py", "package-lock.json"], 900, 1, False),  # a file left out of the size count rides along
        (["d.py"], 200, 1, False)]
    assert parts[0]["units"] == units[:2]
    by_files = pieces.pack([["a"], ["b"], ["c"]], {"a": 1, "b": 1, "c": 1}, limit_bytes=1000, limit_files=2)
    assert [part["files"] for part in by_files] == [["a", "b"], ["c"]]
    many = pieces.pack([["a", "b", "c"]], {"a": 1, "b": 1, "c": 1}, limit_bytes=1000, limit_files=2)
    assert many[0]["over"]
    assert pieces.pack([], {}, 1000, 2) == []
    with pytest.raises(CmemError):
        pieces.pack(units, sizes, limit_bytes=0, limit_files=3)


def _names(rng) -> list:
    """A random change: sources in a few languages, some with a test beside or far from them."""
    names = set()
    for stem in rng.sample(["foo", "bar", "baz", "qux", "app", "db", "cli", "util", "core", "io"], rng.randint(1, 8)):
        ext = rng.choice(["py", "ts", "go", "md"])
        names.add(f"{rng.choice(['src', 'src/pkg', 'lib'])}/{stem}.{ext}")
        if rng.random() < 0.6:
            names.add({"py": f"tests/test_{stem}.py", "ts": f"web/{stem}.test.ts", "go": f"lib/{stem}_test.go",
                       "md": f"docs/{stem}.txt"}[ext])
    return sorted(names)


@pytest.mark.parametrize("seed", range(40))
def test_units_and_pack_put_every_file_of_a_random_change_in_exactly_one_place(seed):
    rng = random.Random(seed)
    names = _names(rng)
    units = pieces.units(names, pairs=[["src/pkg/**", "docs/**"]] if seed % 3 == 0 else [])
    assert sorted(name for unit in units for name in unit) == names
    sizes = {name: rng.randint(1, 3000) for name in names if rng.random() < 0.9}
    limit, limit_files = rng.choice([300, 900, 2500, 10 ** 6]), rng.randint(1, 6)
    parts = pieces.pack(units, sizes, limit, limit_files)
    assert [name for part in parts for name in part["files"]] == [name for unit in units for name in unit]
    for part in parts:
        assert part["bytes"] == sum(sizes.get(name, 0) for name in part["files"])
        assert part["over"] == (part["bytes"] > limit or part["count"] > limit_files)
        assert not part["over"] or len(part["units"]) == 1
    assert pieces.order(units, lambda name: "")["units"] == units


def _file_diff(name, hunks, lines_per_hunk, rng=None):
    """A made-up diff of one file. Every line carries the file and its own number, so none repeats."""
    out = [f"diff --git a/{name} b/{name}\n", "index 1111111..2222222 100644\n", f"--- a/{name}\n", f"+++ b/{name}\n"]
    for hunk in range(hunks):
        count = lines_per_hunk if rng is None else rng.randint(1, lines_per_hunk)
        out.append(f"@@ -{hunk * 100 + 1},0 +{hunk * 100 + 1},{count} @@\n")
        out += [f"+{name} hunk {hunk} line {line}\n" for line in range(count)]
    return "".join(out)


def _check(diff, found, limit):
    """Every byte of the diff is in exactly one piece, and a piece over the limit says so."""
    assert Counter(diff.splitlines(True)) == Counter(
        line for piece in found for line in piece["diff"].splitlines(True))
    assert sum(len(piece["diff"]) for piece in found) == len(diff)
    for piece in found:
        assert piece["bytes"] == len((piece["prefix"] + piece["diff"]).encode())
        assert piece["over"] == (piece["bytes"] > limit)
        assert piece["files"] == [item.path for item in paths.split_diff(piece["prefix"] + piece["diff"])]
        assert set(piece["partial"]) <= set(piece["files"])
    whole = [name for piece in found for name in piece["files"] if name not in piece["partial"]]
    assert len(whole) == len(set(whole))  # a file that was not cut is in one piece only


def test_cut_keeps_a_source_file_with_its_tests_and_fills_pieces():
    diff = "".join(_file_diff(name, 1, 5) for name in ["docs/a.md", "src/foo.py", "src/zed.py", "tests/test_foo.py"])
    limit = len((_file_diff("src/foo.py", 1, 5) + _file_diff("tests/test_foo.py", 1, 5)).encode())
    found = pieces.cut(diff, limit_bytes=limit)
    assert [piece["files"] for piece in found] == [["docs/a.md"], ["src/foo.py", "tests/test_foo.py"], ["src/zed.py"]]
    assert all(not piece["partial"] and not piece["over"] and piece["prefix"] == "" for piece in found)
    _check(diff, found, limit)
    assert [piece["files"] for piece in pieces.cut(diff, limit_bytes=100000)] == [
        ["docs/a.md", "src/foo.py", "tests/test_foo.py", "src/zed.py"]]
    assert pieces.cut("", 1000) == []


def test_cut_splits_one_big_file_between_hunks_and_flags_it():
    big = _file_diff("src/big.py", 6, 10)
    diff = _file_diff("a.md", 1, 2) + big + _file_diff("tests/test_big.py", 1, 2)
    limit = len(big.encode()) // 3
    found = pieces.cut(diff, limit_bytes=limit)
    _check(diff, found, limit)
    cut_up = [piece for piece in found if "src/big.py" in piece["partial"]]
    assert len(cut_up) >= 3 and not any(piece["over"] for piece in found)
    header = big[:big.index("@@")]
    assert cut_up[0]["prefix"] == "" and all(piece["prefix"] == header for piece in cut_up[1:])
    for piece in cut_up:  # a cut falls between hunks, never inside one
        assert all(part.count("@@ -") == 1 for part in paths.split_diff(piece["prefix"] + piece["diff"])[0].hunks)


def test_cut_flags_a_hunk_or_a_binary_file_that_cannot_be_made_smaller():
    binary = "diff --git a/x.bin b/x.bin\nindex 1..2 100644\nGIT binary patch\nliteral 9\n" + "zcmZ\n" * 200 + "\n"
    diff = _file_diff("one_hunk.py", 1, 200) + binary + _file_diff("small.py", 1, 1)
    found = pieces.cut(diff, limit_bytes=400)
    _check(diff, found, 400)
    assert [(piece["files"], piece["over"]) for piece in found] == [
        (["one_hunk.py"], True), (["x.bin"], True), (["small.py"], False)]


@pytest.mark.parametrize("seed", range(40))
def test_cut_puts_every_file_of_a_random_diff_in_exactly_one_place(seed):
    rng = random.Random(seed)
    names = _names(rng)
    diff = "".join(_file_diff(name, rng.randint(1, 5), 30, rng) for name in names)
    limit = rng.choice([300, 900, 2500, 10 ** 6])
    found = pieces.cut(diff, limit, pairs=[["src/pkg/**", "docs/**"]] if seed % 3 == 0 else [])
    _check(diff, found, limit)
    assert sorted({name for piece in found for name in piece["files"]}) == names


def test_file_map_says_what_each_file_holds_or_just_its_path():
    heads = {
        "src/paths.py": '"""Which changed files a rule is about."""\nimport re\n',
        "src/two.py": '#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n\n"""\nSecond line docstring.\n"""\n',
        "web/app.ts": "// The app shell.\nimport x from 'y'\n",
        "web/api.ts": "/**\n * Talks to the API.\n */\n",
        "db/0002.sql": "-- adds the reviews table\nCREATE TABLE reviews (id);\n",
        "docs/guide.md": "# The guide\n\ntext\n",
        "page.html": "<!-- landing page -->\n<html>\n",
        "plain.py": "import os\n",
        "c/x.c": "#include <stdio.h>\n",
        "front.md": "---\ntitle: x\n---\n",
        "web/client.tsx": "'use client'\n// A client component.\n",
        "long.py": "# " + "word " * 100 + "\n",
        "gone.py": None,
    }
    lines = pieces.file_map(list(heads), lambda name: heads[name])
    assert lines[:7] == [
        "src/paths.py: Which changed files a rule is about.", "src/two.py: Second line docstring.",
        "web/app.ts: The app shell.", "web/api.ts: Talks to the API.", "db/0002.sql: adds the reviews table",
        "docs/guide.md: The guide", "page.html: landing page"]
    assert lines[7:11] == ["plain.py", "c/x.c", "front.md", "web/client.tsx: A client component."]
    assert lines[11].startswith("long.py: word word") and len(lines[11]) < 140 and "\n" not in lines[11]
    assert lines[12] == "gone.py"
