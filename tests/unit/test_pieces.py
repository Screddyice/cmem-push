import random

import pytest

from cmem_push import CmemError, pieces


def test_a_source_file_travels_with_its_tests_by_name():
    names = ["README.md", "src/app/foo.py", "src/app/util.py", "tests/e2e/test_foo.py", "tests/unit/test_foo.py",
             "tests/unit/test_other.py", "web/bar.spec.tsx", "web/bar.ts", "web/baz.test.js", "web/baz.js",
             "pkg/conn.go", "pkg/conn_test.go", "java/FooTest.java", "java/Foo.java", "tests/conftest.py"]
    assert pieces.units(names) == [
        ["README.md"], ["java/Foo.java", "java/FooTest.java"], ["pkg/conn.go", "pkg/conn_test.go"],
        ["src/app/foo.py", "tests/e2e/test_foo.py", "tests/unit/test_foo.py"], ["src/app/util.py"],
        ["tests/conftest.py"], ["tests/unit/test_other.py"],  # a test with no changed source is on its own
        ["web/bar.spec.tsx", "web/bar.ts"], ["web/baz.js", "web/baz.test.js"]]


def test_a_test_named_after_an_acronym_or_in_capitals_still_finds_its_source():
    names = ["java/JSON.java", "java/JSONTest.java", "java/HTTPClient.java", "java/HTTPClientTests.java",
             "SRC/APP.PY", "TESTS/TEST_APP.PY", "java/Latest.java", "java/Contest.java"]
    assert pieces.units(names) == [
        ["SRC/APP.PY", "TESTS/TEST_APP.PY"], ["java/Contest.java"], ["java/HTTPClient.java",
        "java/HTTPClientTests.java"], ["java/JSON.java", "java/JSONTest.java"], ["java/Latest.java"]]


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
    assert pieces.units(["b", "a"], pairs=None) == [["a"], ["b"]]  # split.pairs not set


@pytest.mark.parametrize("pairs", [["migrations/**"], [[""]], [7], "x", 7, {"source": "a", "tests": "b"}, [[]],
                                   [{"why": "no globs"}], [{"source": 7}]])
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


def test_units_that_import_each_other_become_one_unit():
    files = {"a.py": "import b\n", "b.py": "import a\n", "c.py": "import a\n", "0.py": "x = 1\n"}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"] == [["0.py"], ["a.py", "b.py"], ["c.py"]]  # they only pass their tests together
    assert found["cycles"] == [["a.py", "b.py"]]
    assert found["sure"] and "a.py and b.py" in found["notes"][0] and "one unit" in found["notes"][0]


def test_a_unit_that_only_waits_on_a_cycle_still_comes_after_it():
    files = {"a_main.py": "import m\n", "m.py": "import z\n", "z.py": "import m\n"}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"] == [["m.py", "z.py"], ["a_main.py"]] and found["cycles"] == [["m.py", "z.py"]]


def test_a_ring_of_three_and_a_second_cycle_are_each_merged_and_still_ordered():
    files = {
        "a.py": "import b\n", "b.py": "import c\n", "c.py": "import a\nimport y\n",  # a ring, after x and y
        "test_a.py": "import a\n", "lone.py": "import c\n", "first.py": "",
        "x.py": "import y\n", "y.py": "import x\n",
    }
    units = [["a.py", "test_a.py"], ["b.py"], ["c.py"], ["first.py"], ["lone.py"], ["x.py"], ["y.py"]]
    found = pieces.order(units, _reader(files))
    assert found["units"] == [["first.py"], ["x.py", "y.py"], ["a.py", "test_a.py", "b.py", "c.py"], ["lone.py"]]
    assert found["cycles"] == [["a.py", "b.py", "c.py"], ["x.py", "y.py"]] and found["sure"]
    assert len(found["notes"]) == 2
    assert sorted(name for unit in found["units"] for name in unit) == sorted(files)


def test_a_cycle_does_not_hide_that_the_order_is_a_guess():
    files = {"a.py": "import b\n", "b.py": "import a\n", "bad.py": "def broken(:\n"}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"] == [["a.py", "b.py"], ["bad.py"]] and not found["sure"]
    assert any("bad.py" in note for note in found["notes"])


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
    assert found["notes"] == ["main.py imports util, which could be one/util.py or two/util.py"]
    assert not found["sure"]
    assert found["units"] == [["one/util.py"], ["two/util.py"], ["main.py"]]  # it waits for both all the same


def test_order_does_not_guess_between_two_files_a_js_alias_could_mean():
    files = {"web/a/types.ts": "", "web/b/types.ts": "", "main.ts": "import type { T } from '@/types'\n"}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert not found["sure"]
    assert found["notes"] == ["main.ts imports @/types, which could be web/a/types.ts or web/b/types.ts"]
    assert found["units"] == [["web/a/types.ts"], ["web/b/types.ts"], ["main.ts"]]  # it waits for both


def test_a_relative_js_import_that_two_files_answer_to_waits_for_both_and_says_so():
    files = {"web/a.ts": "import { b } from './b'\n", "web/b.ts": "", "web/b.tsx": ""}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"] == [["web/b.ts"], ["web/b.tsx"], ["web/a.ts"]] and not found["sure"]
    assert found["notes"] == ["web/a.ts imports ./b, which could be web/b.ts or web/b.tsx"]
    exact = {"web/a.ts": "import './b.tsx'\n", "web/b.ts": "", "web/b.tsx": ""}  # the ending settles it
    found = pieces.order([["web/a.ts"], ["web/b.ts"], ["web/b.tsx"]], _reader(exact))
    assert found["units"] == [["web/b.ts"], ["web/b.tsx"], ["web/a.ts"]] and found["sure"]


def test_an_import_that_only_shares_a_name_with_a_changed_file_can_only_hold_a_unit_back():
    files = {"app.py": "import json\n", "tools/json.py": "", "zed.py": ""}  # json here is the standard library
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"] == [["tools/json.py"], ["app.py"], ["zed.py"]] and found["sure"]


@pytest.mark.parametrize("name", ["api.proto", "main.tf", "Build.kts", "lib.zig", "run.bash", "q.graphql", "a.mm"])
def test_code_whose_imports_are_not_read_makes_the_order_a_guess(name):
    found = pieces.order([[name], ["b.py"]], _reader({"b.py": ""}))
    assert not found["sure"] and name.rpartition(".")[2] in found["notes"][0]


def test_docs_data_and_styles_have_no_imports_to_read():
    names = ["a.md", "b.json", "c.yaml", "d.css", "e.toml", "f.txt", "g.html", "h.sql", "i.png", "LICENSE"]
    assert pieces.order([[name] for name in names], _reader({}))["sure"]


def test_a_declaration_file_is_what_an_import_of_its_plain_name_means():
    files = {"web/a.ts": "import type { T } from './types'\nimport './globals'\n", "web/types.d.ts": "",
             "web/globals.d.mts": ""}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"] == [["web/globals.d.mts"], ["web/types.d.ts"], ["web/a.ts"]] and found["sure"]


def test_a_mocked_module_is_needed_like_an_imported_one():
    files = {"web/a.test.ts": "jest.mock('./zeta')\nvi.mock(\"./yota\", () => ({}))\n"
                              "const real = jest.requireActual('./xi')\n",
             "web/xi.ts": "", "web/yota.ts": "", "web/zeta.ts": ""}
    found = pieces.order([[name] for name in sorted(files)], _reader(files))
    assert found["units"][-1] == ["web/a.test.ts"] and found["sure"]


def test_a_python_test_waits_for_the_conftest_files_above_it():
    files = {"tests/conftest.py": "", "tests/unit/conftest.py": "", "tests/unit/a/test_x.py": "def test(): pass\n",
             "other/test_y.py": ""}
    units = [["other/test_y.py"], ["tests/unit/a/test_x.py"], ["tests/unit/conftest.py"], ["tests/conftest.py"]]
    found = pieces.order(units, _reader(files))
    assert found["units"] == [["other/test_y.py"], ["tests/conftest.py"], ["tests/unit/conftest.py"],
                              ["tests/unit/a/test_x.py"]] and found["sure"]


def test_a_file_ending_in_capitals_is_read_or_reported_like_any_other():
    found = pieces.order([["MAIN.GO"], ["b.py"]], _reader({"b.py": ""}))
    assert not found["sure"] and ".go" in found["notes"][0]
    files = {"A.PY": "import b\n", "b.py": ""}
    assert pieces.order([["A.PY"], ["b.py"]], _reader(files))["units"] == [["b.py"], ["A.PY"]]


def test_a_deleted_test_needs_no_conftest_and_a_kept_one_still_does():
    files = {"tests/conftest.py": "", "tests/test_gone.py": None, "tests/test_kept.py": ""}
    units = [["tests/test_gone.py"], ["tests/test_kept.py"], ["tests/conftest.py"]]
    found = pieces.order(units, _reader(files))
    assert found["units"] == [["tests/test_gone.py"], ["tests/conftest.py"], ["tests/test_kept.py"]]
    assert found["sure"]


@pytest.mark.parametrize("seed", range(60))
def test_order_of_a_random_import_graph_never_puts_a_file_before_what_it_imports(seed):
    rng = random.Random(seed)
    names = [f"m{n}.py" for n in range(rng.randint(1, 12))]
    imports = {name: rng.sample(names, rng.randint(0, min(3, len(names)))) if rng.random() < 0.7 else []
               for name in names}
    files = {name: "".join(f"import {other[:-3]}\n" for other in imports[name]) for name in names}
    units = [[name] for name in names]
    rng.shuffle(units)
    found = pieces.order(units, _reader(files))
    assert found["sure"] and sorted(name for unit in found["units"] for name in unit) == sorted(names)
    place = {name: at for at, unit in enumerate(found["units"]) for name in unit}
    for name in names:
        for other in imports[name]:
            assert place[other] <= place[name], (name, other)

    def reaches(start):
        seen, todo = set(), [start]
        while todo:
            for other in imports[todo.pop()]:
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
        return seen

    for one in names:  # two files share a unit exactly when each imports the other, directly or not
        for two in names:
            together = one == two or (two in reaches(one) and one in reaches(two))
            assert (place[one] == place[two]) == together, (one, two)
    assert sorted(map(sorted, found["cycles"])) == sorted(sorted(unit) for unit in found["units"] if len(unit) > 1)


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


@pytest.mark.parametrize("line", [
    "const dep = jest.requireMock('./dep')", "jest.unstable_mockModule('./dep', () => ({}))",
    "const dep = await vi.importMock('./dep')", "vi.unmock('./dep')", "const load = lazy(`./dep`)",
    "new Worker(new URL('./dep.ts', import.meta.url))", "jest.setMock('@/dep', {})",
])
def test_a_quoted_path_to_a_changed_file_is_an_import_whatever_function_it_is_given_to(line):
    """A list of function names always misses one; a path that resolves to a changed file does not."""
    files = {"src/a.test.ts": line, "src/dep.ts": "export const dep = 1"}
    result = pieces.order([["src/a.test.ts"], ["src/dep.ts"]], files.get)
    assert result["units"] == [["src/dep.ts"], ["src/a.test.ts"]] and result["sure"]


def test_a_dot_in_quotes_that_is_not_an_import_is_not_a_path():
    files = {"src/a.ts": "const parts = name.split('.')", "src/index.ts": "import './a'"}
    result = pieces.order([["src/a.ts"], ["src/index.ts"]], files.get)
    assert result["units"] == [["src/a.ts"], ["src/index.ts"]] and result["cycles"] == []


def test_a_test_that_fits_two_sources_equally_well_travels_with_both():
    """Picking one left the other to be opened with no test."""
    assert pieces.units(["src/foo.py", "lib/foo.py", "tests/test_foo.py"]) == [
        ["lib/foo.py", "src/foo.py", "tests/test_foo.py"]]
    assert pieces.units(["src/x/foo.py", "src/y/foo.py", "tests/x/test_foo.py"]) == [
        ["src/x/foo.py", "tests/x/test_foo.py"], ["src/y/foo.py"]]  # one clearly nearer is still the one
