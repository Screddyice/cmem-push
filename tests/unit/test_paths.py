import subprocess

import pytest

from cmem_push import CmemError, gitio, paths


@pytest.mark.parametrize("path, glob, wanted", [
    ("README.md", "README.md", True),
    ("docs/README.md", "README.md", False),           # a glob starts at the repo root
    ("docs/README.md", "**/README.md", True),
    ("README.md", "**/README.md", True),              # ** is any number of folders, none included
    ("a/b/c/x.py", "a/**/x.py", True),
    ("a/x.py", "a/**/x.py", True),
    ("ab/x.py", "a/**/x.py", False),
    ("src/x.py", "src/*.py", True),
    ("src/sub/x.py", "src/*.py", False),              # * stops at a slash
    ("src/sub/x.py", "src/*/x.py", True),
    ("src/a/b/x.py", "src/*/x.py", False),
    ("dist/a/b.js", "dist/", True),                   # a trailing slash is everything under the folder
    ("dist/a/b.js", "dist/**", True),
    ("dist", "dist/**", False),
    ("distant/a.js", "dist/", False),
    ("dist/a.js", "dist", False),                     # a bare name is one file, not a folder
    ("anything/at/all", "**", True),
    ("a/b.lock", "**/*.lock", True),
    ("a/b.lock", "*.lock", False),
    ("x.py", "?.py", True),
    ("xy.py", "?.py", False),
    ("a/b", "a?b", False),                            # ? is not a slash either
    ("v1.txt", "v[0-9].txt", True),
    ("va.txt", "v[!0-9].txt", True),
    ("v1.txt", "v[!0-9].txt", False),
    ("a/b", "a[!x]b", False),                         # nor is "anything but x"
    ("a[1].txt", "a[1].txt", False),
    ("a[.txt", "a[.txt", True),                       # a [ that never closes is itself
    ("a[b/c]d", "a[b/c]d", True),                     # a slash ends the name, so this [ never closes
    ("ab/c]d", "a[b/c]d", False),
    ("a/d", "a[b/c]d", False),                        # and no class can ever hold a slash
    ("a/b", "a[/]b", False),
    ("a+b(1).txt", "a+b(1).txt", True),               # regex characters are plain text
    ("ab.txt", "a+b(1).txt", False),
    ("src/x.py", "./src/x.py", True),
    ("src/x.py", "/src/x.py", True),
    ("./src/x.py", "src/x.py", True),
    ("/src/x.py", "src/x.py", True),                  # a path may carry the same root markers as a glob
    ("/src/x.py", "/src/x.py", True),
    ("src//x.py", "src/x.py", True),
    ("././src/./x.py", "src/x.py", True),
    ("/dist/a.js", "dist/", True),
    ("/distant/a.js", "dist/", False),
    ("src/x.PY", "src/x.py", False),                  # case counts
    ("a/b/c", "a/**b/c", True),                       # ** inside a name is a plain *
    ("a/x/b/c", "a/**b/c", False),
    ("a/b/c/d", "a/**/**/d", True),
    ("src/a\nb.py", "src/*.py", True),                # a newline in a name does not end the match
])
def test_matches_one_glob(path, glob, wanted):
    assert paths.matches(path, [glob]) is wanted


def test_matches_any_glob_in_the_list_and_none_in_an_empty_list():
    assert paths.matches("b.txt", ["a.txt", "b.txt"])
    assert not paths.matches("b.txt", [])


@pytest.mark.parametrize("bad", ["", "   ", None, 7, "/", "./", "[z-a]"])
def test_a_glob_that_is_empty_or_not_text_is_a_config_error(bad):
    with pytest.raises(CmemError) as caught:
        paths.matches("a.txt", [bad])
    assert caught.value.exit_code == 2


def test_a_single_string_instead_of_a_list_of_globs_is_a_config_error():
    with pytest.raises(CmemError) as caught:
        paths.matches("abc", "abc")  # would otherwise be read as the globs "a", "b" and "c"
    assert caught.value.exit_code == 2


NAMES = ["dist/app.js", "src/app.py", "LICENSE", "onboarding/intro.md", "src/cloud/sync.py"]


def test_groups_keep_why_and_owners_per_entry():
    found = paths.groups(
        NAMES, generated=["dist/"], forbidden=[{"glob": "LICENSE", "why": "legal text"}],
        protected=[{"glob": "onboarding/**", "why": "owner's voice", "owners": ["ada"]}],
        flagged=[{"glob": "src/cloud/**", "why": "hosted boundary"}, {"glob": "src/**", "why": "core"}])
    assert found["generated"] == [{"path": "dist/app.js", "glob": "dist/", "why": ""}]
    assert found["forbidden"] == [{"path": "LICENSE", "glob": "LICENSE", "why": "legal text"}]
    assert found["protected"] == [{"path": "onboarding/intro.md", "glob": "onboarding/**",
                                   "why": "owner's voice", "owners": ["ada"]}]
    assert [(hit["path"], hit["why"]) for hit in found["flagged"]] == [
        ("src/app.py", "core"), ("src/cloud/sync.py", "hosted boundary"), ("src/cloud/sync.py", "core")]


def test_a_path_written_with_a_leading_slash_still_hits_its_rule():
    found = paths.groups(["/LICENSE", "./dist/app.js", "/src/cloud/sync.py"], generated=["dist/"],
                         forbidden=["LICENSE"], protected=[{"glob": "src/cloud/**", "owners": ["ada"]}],
                         flagged=[{"glob": "src/**", "why": "core"}])
    assert [hit["path"] for hit in found["forbidden"]] == ["/LICENSE"]  # the name comes back as it was given
    assert [hit["path"] for hit in found["generated"]] == ["./dist/app.js"]
    assert [hit["path"] for hit in found["protected"]] == ["/src/cloud/sync.py"]
    assert [hit["path"] for hit in found["flagged"]] == ["/src/cloud/sync.py"]
    assert len(paths.forbidden_gate(["/LICENSE"], forbidden=["LICENSE"])) == 1
    assert len(paths.protected_gate(["/src/cloud/sync.py"], [{"glob": "src/cloud/**", "owners": ["ada"]}],
                                    author="bob", approved=False)) == 1


def test_groups_with_no_rules_are_all_empty():
    assert paths.groups(NAMES) == {"generated": [], "forbidden": [], "protected": [], "flagged": []}


@pytest.mark.parametrize("entry", [{"why": "no glob"}, 5, {"glob": ""}, {"glob": "a", "owners": "ada"},
                                   {"glob": "a", "owners": [""]}, {"glob": "a", "owners": ["ada", " "]}])
def test_a_broken_group_entry_is_a_config_error(entry):
    with pytest.raises(CmemError) as caught:
        paths.groups(NAMES, protected=[entry])
    assert caught.value.exit_code == 2 and "paths.protected" in str(caught.value)


def test_readme_gate():
    assert paths.readme_gate(["src/a.py", "README.md"]) == []
    assert paths.readme_gate(["src/a.py", "Readme.md"]) == []
    assert paths.readme_gate(["src/a.py", "/README.md"]) == []
    assert paths.readme_gate(["src/a.py", "./readme.md"]) == []
    assert paths.readme_gate(["src/a.py"], required=False) == []
    assert paths.readme_gate([]) == []  # nothing changed, nothing to describe
    failures = paths.readme_gate(["src/a.py", "docs/README.md"])
    assert len(failures) == 1 and "gates.readme" in failures[0]


def test_forbidden_gate_names_the_rule_the_file_and_the_reason():
    failures = paths.forbidden_gate(NAMES, forbidden=[{"glob": "LICENSE", "why": "legal text"}],
                                    generated=["dist/"])
    assert len(failures) == 2
    assert "paths.forbidden" in failures[0] and "LICENSE" in failures[0] and "legal text" in failures[0]
    assert "paths.generated" in failures[1] and "dist/app.js" in failures[1]
    assert paths.forbidden_gate(["src/app.py"], forbidden=[{"glob": "LICENSE", "why": "x"}]) == []


def test_forbidden_gate_gives_the_reason_for_a_generated_file_too():
    failures = paths.forbidden_gate(NAMES, generated=[{"glob": "dist/", "why": "built by make bundle"}])
    assert len(failures) == 1 and "paths.generated" in failures[0] and "built by make bundle" in failures[0]
    assert "()" not in paths.forbidden_gate(NAMES, generated=["dist/"])[0]  # no reason, no empty brackets


def test_protected_gate_lets_an_owner_or_an_approved_pr_through():
    rules = [{"glob": "onboarding/**", "why": "owner's voice", "owners": ["Ada"]}]
    assert paths.protected_gate(NAMES, rules, author="ada", approved=False) == []  # logins ignore case
    assert paths.protected_gate(NAMES, rules, author="bob", approved=True) == []
    assert paths.protected_gate(["src/app.py"], rules, author="bob", approved=False) == []
    failures = paths.protected_gate(NAMES, rules, author="bob", approved=False)
    assert len(failures) == 1
    for word in ("paths.protected", "onboarding/intro.md", "bob", "Ada", "owner's voice"):
        assert word in failures[0]


@pytest.mark.parametrize("author", [None, ""])
def test_protected_gate_an_author_with_no_login_owns_nothing(author):
    rules = [{"glob": "onboarding/**", "owners": ["Ada"]}, {"glob": "src/cloud/**", "owners": ["ada", "bob"]}]
    failures = paths.protected_gate(NAMES, rules, author=author, approved=False)
    assert len(failures) == 2  # one per protected file, each naming its own owners
    assert "onboarding/intro.md" in failures[0] and "An unknown author is not an owner (owners: Ada)" in failures[0]
    assert "src/cloud/sync.py" in failures[1] and "(owners: ada, bob)" in failures[1]
    assert paths.protected_gate(NAMES, rules, author=author, approved=True) == []


def test_size_gate_passes_at_the_limit_and_fails_one_over():
    at = paths.Size(bytes=35000, files=50)
    assert paths.size_gate(at, 35000, 50) == []
    failures = paths.size_gate(paths.Size(bytes=35001, files=51), 35000, 50)
    assert len(failures) == 2
    assert "limits.diff_bytes" in failures[0] and "35,001" in failures[0] and "35,000" in failures[0]
    assert "limits.files" in failures[1] and "51" in failures[1]
    assert paths.size_gate({"bytes": 10, "files": 1}, 35000, 50) == []


DIFF = """diff --git a/src/app.py b/src/app.py
index 1111111..2222222 100644
--- a/src/app.py
+++ b/src/app.py
@@ -1,4 +1,5 @@
 import os
-old = 1
+new = 1
+model = "claude-3-opus-20240229"

 def main():
@@ -10,2 +11,3 @@ def main():
     pass
+++ b/not/a/header

diff --git a/old name.txt b/new name.txt
similarity index 80%
rename from old name.txt
rename to new name.txt
index 3333333..4444444 100644
--- a/old name.txt\t
+++ b/new name.txt\t
@@ -1,2 +1,2 @@
 kept
-gone
+added in the renamed file
\\ No newline at end of file
diff --git a/logo.png b/logo.png
index 5555555..6666666 100644
Binary files a/logo.png and b/logo.png differ
diff --git "a/caf\\303\\251 \\"x\\".txt" "b/caf\\303\\251 \\"x\\".txt"
new file mode 100644
index 0000000..7777777
--- /dev/null
+++ "b/caf\\303\\251 \\"x\\".txt"
@@ -0,0 +1 @@
+bonjour
diff --git a/gone.py b/gone.py
deleted file mode 100644
index 8888888..0000000
--- a/gone.py
+++ /dev/null
@@ -1,2 +0,0 @@
-++ b/src/fake.py
-x = 1
diff --git a/moved.sh b/moved2.sh
similarity index 100%
rename from moved.sh
rename to moved2.sh
diff --git a/run.sh b/run.sh
old mode 100644
new mode 100755
"""


def test_added_lines_gives_path_line_number_and_text():
    assert paths.added_lines(DIFF) == [
        ("src/app.py", 2, "new = 1"),
        ("src/app.py", 3, 'model = "claude-3-opus-20240229"'),
        ("src/app.py", 12, "++ b/not/a/header"),  # an added line that looks like a file header
        ("new name.txt", 2, "added in the renamed file"),
        ('café "x".txt', 1, "bonjour"),
    ]


def test_added_lines_of_a_real_diff_are_the_lines_of_the_new_files(change):
    repo, base, head = change
    added = paths.added_lines(paths.diff(repo.path, base, head))
    assert {path for path, _, _ in added} >= {"src/app.py", "tests/test_app.py", "web/yarn.lock"}
    for path, number, text in added:
        assert (repo.path / path).read_bytes().decode().split("\n")[number - 1] == text
    assert ("src/app.py", 4, "with a \r inside and caf\u00e9") in added  # a lone \r does not end a line
    counted = repo.git("diff", "--numstat", base, head).splitlines()  # "added<TAB>removed<TAB>name" per file
    assert len(added) == sum(int(line.split("\t")[0]) for line in counted if line[0] != "-")  # none missed
    assert len({(path, number) for path, number, _ in added}) == len(added)


def test_split_diff_names_every_file_and_keeps_every_byte():
    files = paths.split_diff(DIFF)
    assert [(f.path, f.old_path, f.binary, len(f.hunks)) for f in files] == [
        ("src/app.py", "src/app.py", False, 2),
        ("new name.txt", "old name.txt", False, 1),
        ("logo.png", "logo.png", True, 0),
        ('café "x".txt', 'café "x".txt', False, 1),
        ("gone.py", "gone.py", False, 1),
        ("moved2.sh", "moved.sh", False, 0),
        ("run.sh", "run.sh", False, 0),
    ]
    assert "".join(f.text for f in files) == DIFF
    assert files[0].hunks[1].startswith("@@ -10,2 +11,3 @@")


def test_split_diff_of_nothing_is_empty_and_of_other_text_is_an_error():
    assert paths.split_diff("") == []
    with pytest.raises(CmemError):
        paths.split_diff("this is not a diff\n")


def test_text_before_the_first_file_stays_with_it():
    text = "commit abc\nAuthor: someone\n\n" + DIFF
    assert "".join(f.text for f in paths.split_diff(text)) == text


def test_pattern_hits_only_on_added_lines_and_only_in_the_named_paths():
    dated = {"name": "dated model id", "pattern": r"claude-[a-z0-9-]+-\d{8}"}
    assert paths.pattern_hits(DIFF, [dated]) == [
        {"name": "dated model id", "path": "src/app.py", "line": 3,
         "text": 'model = "claude-3-opus-20240229"'}]
    assert paths.pattern_hits(DIFF, [{**dated, "paths": ["docs/**"]}]) == []
    assert len(paths.pattern_hits(DIFF, [{**dated, "paths": ["src/**"]}])) == 1
    assert paths.pattern_hits(DIFF, [{"name": "removed", "pattern": "old = 1"}]) == []  # a removed line
    assert paths.pattern_hits(DIFF, [{"name": "context", "pattern": "import os"}]) == []
    assert paths.pattern_hits(DIFF, []) == []


@pytest.mark.parametrize("entry", [{"name": "x", "pattern": "("}, {"name": "x"}, {"pattern": "x"}, "x",
                                   {"name": "x", "pattern": ""}])
def test_a_broken_pattern_entry_is_a_config_error(entry):
    with pytest.raises(CmemError) as caught:
        paths.pattern_hits(DIFF, [entry])
    assert caught.value.exit_code == 2 and "gates.patterns" in str(caught.value)


@pytest.mark.parametrize("pattern", ["x*", "", "^", r"\s*$", "(?:TODO)?", "a|"])
def test_a_pattern_that_matches_an_empty_line_is_a_config_error(pattern):
    with pytest.raises(CmemError) as caught:  # it would flag every added line
        paths.pattern_hits(DIFF, [{"name": "too wide", "pattern": pattern}])
    assert caught.value.exit_code == 2 and "gates.patterns" in str(caught.value)
    if pattern:
        assert "too wide" in str(caught.value) and "empty line" in str(caught.value)


def _wc(repo, base, head, *names):
    """What the size rule says to run: git diff --no-ext-diff --unified=3 BASE HEAD | wc -c."""
    done = subprocess.run(["git", "diff", "--no-ext-diff", "--unified=3", base, head, "--", *names],
                          cwd=repo, capture_output=True, check=True)
    return len(done.stdout)


@pytest.fixture
def change(git_repo):
    """A base commit, then one commit that touches every kind of file measure has to tell apart."""
    git_repo.commit(".gitattributes", "build/out.js linguist-generated\nvendor/** linguist-generated=true\n")
    git_repo.commit("src/app.py", "one\ntwo\nthree\n")
    (git_repo.path / "logo.bin").write_bytes(b"\x00\x01\x02" * 50)
    git_repo.git("add", "logo.bin")
    base = git_repo.commit("old name.txt", "".join(f"line {n}\n" for n in range(30)))
    git_repo.git("mv", "old name.txt", "new name.txt")
    (git_repo.path / "logo.bin").write_bytes(b"\x00\x09\x08" * 60)
    for name, content in {
        "src/app.py": "one\n2\nthree\nwith a \r inside and café\n", "new name.txt": None,
        "package-lock.json": "{}\n", "web/yarn.lock": "# lock\n", "build/out.js": "built()\n",
        "vendor/lib/x.js": "x()\n", "docs/notes.md": "notes\n", "tests/test_app.py": "assert True\n",
        'docs/caf\u00e9 "q".md': "a name git has to quote\n",
    }.items():
        if content is not None:
            (git_repo.path / name).parent.mkdir(parents=True, exist_ok=True)
            (git_repo.path / name).write_text(content, newline="")
        git_repo.git("add", "-A")
    git_repo.git("commit", "-m", "the change")
    return git_repo, base, git_repo.git("rev-parse", "HEAD")


def test_measure_counts_what_a_reviewer_reads_and_says_what_it_left_out(change):
    repo, base, head = change
    size = paths.measure(repo.path, base, head, exclude=["docs/**"])
    assert size.left_out == {
        "package-lock.json": "lockfile", "web/yarn.lock": "lockfile", "docs/notes.md": "excluded by docs/**",
        'docs/caf\u00e9 "q".md': "excluded by docs/**",
        "build/out.js": "generated (linguist-generated)", "vendor/lib/x.js": "generated (linguist-generated)",
        "logo.bin": "binary"}
    assert sorted(size.sizes) == ["new name.txt", "src/app.py", "tests/test_app.py"]
    assert size.files == 3
    assert size.bytes == sum(size.sizes.values())
    assert size.bytes == _wc(repo.path, base, head, "src/app.py", "tests/test_app.py", "old name.txt",
                             "new name.txt")
    assert paths.size_gate(size, size.bytes, 3) == [] and len(paths.size_gate(size, size.bytes - 1, 2)) == 2
    assert size.to_dict()["files"] == 3


@pytest.fixture
def hunks(git_repo):
    """A file changed in three places (two near enough to share a hunk) and a block added to another."""
    lines = [f"line {n}\n" if n % 7 else "\n" for n in range(60)]
    blocks = [f"/**\n * what {n} does\n */\nrun{n}()\n" for n in range(6)]
    git_repo.commit("src/blocks.js", "".join(blocks))  # a new block here can be shown two ways
    base = git_repo.commit("src/long.py", "".join(lines))
    for at in (5, 10, 40):
        lines[at] = f"changed {at}\n"
    git_repo.commit("src/blocks.js", "".join([*blocks[:3], "/**\n * a new one\n */\nfresh()\n", *blocks[3:]]))
    return git_repo, base, git_repo.commit("src/long.py", "".join(lines))


def test_measure_of_a_file_with_several_hunks_is_the_plain_unified_3_diff(hunks):
    repo, base, head = hunks
    text = paths.diff(repo.path, base, head)
    long = paths.split_diff(text)[1]
    assert long.path == "src/long.py" and len(long.hunks) == 2  # hunks fuse and split as in plain git
    assert paths.measure(repo.path, base, head).bytes == _wc(repo.path, base, head) == len(text.encode())
    assert [number for path, number, _ in paths.added_lines(text) if path == long.path] == [6, 11, 41]
    assert [line for path, _, line in paths.added_lines(text) if path == "src/blocks.js"] == [
        "/**", " * a new one", " */", "fresh()"]  # the block as it was written, not shifted by a line


def test_the_diff_is_the_same_whatever_the_persons_git_config_says(hunks, change, sandbox):
    before = [paths.diff(repo.path, base, head) for repo, base, head in (hunks, change)]
    sizes = [paths.measure(repo.path, base, head) for repo, base, head in (hunks, change)]
    with (sandbox / ".gitconfig").open("a") as config:
        config.write("[diff]\n\tinterHunkContext = 9\n\tcontext = 1\n\tnoprefix = true\n\talgorithm = patience\n"
                     "\trenames = false\n\tmnemonicPrefix = true\n\tsuppressBlankEmpty = true\n"
                     "\texternal = /usr/bin/false\n\trelative = true\n\tindentHeuristic = false\n"
                     f"\torderFile = {sandbox / 'order'}\n\trenameLimit = 1\n\tsubmodule = log\n"
                     f"[color]\n\tui = always\n\tdiff = always\n[core]\n\tquotePath = false\n"
                     f"\tattributesFile = {sandbox / 'attributes'}\n")
    (sandbox / "order").write_text("web/*\ntests/*\nsrc/long.py\n")  # last files first
    (sandbox / "attributes").write_text("*.py binary linguist-generated\n*.txt -diff\n")
    (sandbox / ".config" / "git").mkdir(parents=True)
    (sandbox / ".config" / "git" / "attributes").write_text("*.js binary linguist-generated\n")
    assert [paths.diff(repo.path, base, head) for repo, base, head in (hunks, change)] == before
    assert [paths.measure(repo.path, base, head) for repo, base, head in (hunks, change)] == sizes


def test_measure_of_no_change_is_zero(change):
    repo, _, head = change
    assert paths.measure(repo.path, head, head) == paths.Size(bytes=0, files=0)


def test_a_pr_cannot_mark_its_own_files_generated(git_repo):
    base = git_repo.git("rev-parse", "HEAD")
    git_repo.commit(".gitattributes", "*.py linguist-generated\n")
    head = git_repo.commit("big.py", "x = 1\n" * 100)
    size = paths.measure(git_repo.path, base, head)
    assert "big.py" in size.sizes and size.left_out == {}  # the base's attributes decide, not the PR's


def test_a_pr_cannot_mark_its_own_files_binary(git_repo):
    base = git_repo.git("rev-parse", "HEAD")
    git_repo.commit(".gitattributes", "*.py binary\n*.md -diff\n")
    git_repo.commit("notes.md", "words\n" * 40)
    head = git_repo.commit("big.py", 'model = "claude-3-opus-20240229"\n' * 100)  # head is checked out here
    size = paths.measure(git_repo.path, base, head)
    assert sorted(size.sizes) == [".gitattributes", "big.py", "notes.md"] and size.left_out == {}
    assert size.sizes["big.py"] > 3000
    text = paths.diff(git_repo.path, base, head)
    assert len(paths.pattern_hits(text, [{"name": "dated", "pattern": r"claude-[a-z0-9-]+-\d{8}"}])) == 100


def test_the_base_can_mark_a_file_binary(git_repo):
    git_repo.commit(".gitattributes", "*.dat binary\n")
    base = git_repo.commit("table.dat", "1,2,3\n")
    head = git_repo.commit("table.dat", "1,2,3\n4,5,6\n")
    assert paths.measure(git_repo.path, base, head).left_out == {"table.dat": "binary"}


def test_a_git_too_old_to_read_attributes_from_the_base_says_so(git_repo, monkeypatch):
    def old_git(argv, **_):
        return subprocess.CompletedProcess(argv, 129, b"", b"unknown option: --attr-source=main\nusage: git ...")

    monkeypatch.setattr(paths.subprocess, "run", old_git)
    with pytest.raises(gitio.GitError) as caught:
        paths.measure(git_repo.path, "main", "HEAD")
    assert "git 2.41 or newer is needed" in str(caught.value) and caught.value.exit_code == 3


def test_size_gate_says_what_is_wrong_with_a_size_it_cannot_read():
    for broken in ({"bytes": 10}, {"files": 1}, {}, {"bytes": "10", "files": 1}, {"bytes": 1, "files": None}):
        with pytest.raises(CmemError) as caught:
            paths.size_gate(broken, 35000, 50)
        assert "bytes" in str(caught.value) and "files" in str(caught.value)


def test_added_lines_of_a_crlf_file_come_without_the_line_end():
    text = "diff --git a/w.txt b/w.txt\n--- a/w.txt\n+++ b/w.txt\n@@ -1 +1,2 @@\n one\r\n+two\r\n"
    assert paths.added_lines(text) == [("w.txt", 2, "two")]  # so a rule ending in $ reads a Windows file too


def test_measure_fails_loudly_on_a_ref_that_does_not_exist_or_looks_like_an_option(git_repo):
    with pytest.raises(gitio.GitError):
        paths.measure(git_repo.path, "no-such-ref", "HEAD")
    with pytest.raises(gitio.GitError):
        paths.measure(git_repo.path, "--output=/tmp/x", "HEAD")
    with pytest.raises(gitio.GitError):
        paths.measure(git_repo.path, "HEAD", "main\0x")

@pytest.mark.parametrize("path, glob, wanted", [
    ("a", "[!]]", True), ("]", "[!]]", False), ("a", "[^]]", True), ("]", "[]]", True), ("a", "[]]", False),
    ("]", "[]a]", True), ("b", "[!]a]", True), ("a", "[!]a]", False),
])
def test_a_bracket_right_after_the_opening_is_a_member_of_the_class(path, glob, wanted):
    """As in git and fnmatch. Closing the class one bracket early made a rule quietly match nothing."""
    assert paths.matches(path, [glob]) is wanted


@pytest.mark.parametrize("group", ["generated", "forbidden", "protected", "flagged"])
@pytest.mark.parametrize("entries", ["LICENSE", {"glob": "LICENSE"}])
def test_a_group_that_is_not_a_list_is_refused_not_read_as_nothing(group, entries):
    with pytest.raises(CmemError, match=f"paths.{group}") as caught:
        paths.groups(["LICENSE"], **{group: entries})
    assert caught.value.exit_code == 2


@pytest.mark.parametrize("names", ["LICENSE", b"LICENSE", None, [None], ["a.py", 7]])
def test_changed_files_that_are_not_a_list_of_names_are_refused_not_read_letter_by_letter(names):
    """One name passed as text would match no rule, and the gate would let the change through."""
    for gate in (lambda: paths.forbidden_gate(names, forbidden=["LICENSE"]), lambda: paths.groups(names),
                 lambda: paths.readme_gate(names),
                 lambda: paths.protected_gate(names, [{"glob": "LICENSE", "owners": ["ada"]}], "bob", False)):
        with pytest.raises(TypeError, match="list of file names"):
            gate()
