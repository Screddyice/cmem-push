import pytest

from cmem_push import CmemError, paths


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
