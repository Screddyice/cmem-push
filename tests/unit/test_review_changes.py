"""changes.py: the hash a pass belongs to stands for the lines a diff adds and removes, and their files."""
import pytest

from cmem_push import CmemError, changes, paths


def one(body, name="app.py", at="@@ -1,3 +1,4 @@", header="index 1111111..2222222 100644\n"):
    return f"diff --git a/{name} b/{name}\n{header}--- a/{name}\n+++ b/{name}\n{at}\n{body}"


BASE = one(" a\n-b\n+c\n+d\n e\n")


def test_line_numbers_context_and_object_ids_do_not_change_the_hash():
    digest = changes.digest(BASE)
    assert len(digest) == 16 and int(digest, 16) >= 0 and digest == changes.digest(BASE)
    moved = one(" other\n-b\n+c\n+d\n lines\n", at="@@ -90,3 +120,4 @@ def somewhere():", header="index 3333333..4444444 100644\n")
    assert changes.digest(moved) == digest
    apart = one(" a\n-b\n+c\n x\n@@ -40,2 +41,3 @@\n y\n+d\n z\n")
    assert changes.digest(apart) == digest, "context that changed can join or part two hunks"


@pytest.mark.parametrize("other", [
    one(" a\n-b\n+c\n+D\n e\n"), one(" a\n+c\n+d\n e\n"), one(" a\n-b\n+d\n+c\n e\n"), one(" a\n-b\n+c\n+d \n e\n"),
    one(" a\n-b\n+c\n+d\r\n e\n"), one(" a\n-b\n+c\n+d\n e\n", name="lib.py"), one(" a\n-b\n-c\n+d\n e\n"),
    one(" a\n-b\n+c\n+d\n\\ No newline at end of file\n"), BASE + one("+x\n", name="b.py"),
    one(" a\n-b\n+c\n+d\n e\n", header="old mode 100644\nnew mode 100755\nindex 1111111..2222222\n"),
    one(" a\n-b\n+c\n+d\n e\n", header="rename from old.py\nrename to app.py\n")])
def test_any_change_to_a_line_a_file_name_or_a_mode_changes_the_hash(other):
    assert changes.digest(other) != changes.digest(BASE)


def test_a_marker_after_an_unchanged_last_line_is_context():
    assert changes.digest(one(" a\n-b\n+c\n+d\n e\n\\ No newline at end of file\n")) == changes.digest(BASE)


def test_lines_of_one_file_cannot_pass_for_lines_of_another():
    two = one("+x\n+y\n", name="a.py") + one("+z\n", name="b.py")
    assert changes.digest(two) != changes.digest(one("+x\n", name="a.py") + one("+y\n+z\n", name="b.py"))


def test_a_binary_file_is_known_by_its_object_ids():
    def binary(ids):
        return f"diff --git a/logo.png b/logo.png\nindex {ids} 100644\nBinary files a/logo.png and b/logo.png differ\n"
    assert changes.digest(binary("1111111..2222222")) != changes.digest(binary("1111111..3333333"))


def test_bytes_that_are_not_text_count_and_text_that_is_no_diff_is_refused():
    assert changes.digest(one("+caf\udce9\n")) != changes.digest(one("+caf?\n"))
    with pytest.raises(CmemError, match="not a unified git diff"):
        changes.digest("hello\n")


def test_the_same_change_on_a_file_that_moved_under_it_has_the_same_hash(git_repo):
    lines = [f"line {n}\n" for n in range(40)]
    base = git_repo.commit("app.py", "".join(lines))
    head = git_repo.commit("app.py", "".join(lines[:20] + ["new\n"] + lines[21:]))
    git_repo.git("checkout", "-q", "-B", "restacked", base)
    below = git_repo.commit("app.py", "".join(["top\n"] * 5 + lines[:18] + ["near\n"] + lines[19:]))
    again = git_repo.commit("app.py", "".join(["top\n"] * 5 + lines[:18] + ["near\n", lines[19], "new\n"] + lines[21:]))
    first, second = paths.diff(git_repo.path, base, head), paths.diff(git_repo.path, below, again)
    assert first != second and changes.digest(first) == changes.digest(second)
