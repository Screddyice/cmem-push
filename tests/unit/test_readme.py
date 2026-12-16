import pytest

from cmem_push import readme

BEFORE = "# widget\n\nIt does things.\n\n## Use\n\nRun it.\n"
AFTER = ("# widget\n\nIt does many things.\n\n## Alpha\n\nalpha sorts the list.\n\n## Beta\n\nbeta prints it.\n\n"
         "```\nrun beta\n\nrun beta again\n```\n\n## Use\n\nRun it.\n")


def part(*files, size=100):
    return {"units": [list(files)], "files": list(files), "bytes": size, "count": len(files), "over": False}


def share(parts, before=BEFORE, after=AFTER, limit=2000, files=50):
    return readme.share(parts, "README.md", before, after, limit, files)


def test_bits_are_whole_paragraphs_with_their_heading_and_a_fence_is_never_cut():
    found = readme.bits(BEFORE, AFTER)
    assert ["".join(lines) for _, _, lines in found] == [
        "It does many things.\n", "\n## Alpha\n\nalpha sorts the list.\n", "\n## Beta\n\nbeta prints it.\n",
        "\n```\nrun beta\n\nrun beta again\n```\n"]
    assert readme.apply(BEFORE, found, range(4)) == AFTER and readme.apply(BEFORE, found, ()) == BEFORE
    assert readme.apply(BEFORE, found, {2}) == BEFORE.replace("\n## Use", "\n## Beta\n\nbeta prints it.\n\n## Use")


@pytest.mark.parametrize("before, after", [
    ("", "# new\n\nAll of it.\n"), ("a\nb", "a\nb\n\nc\n"), ("a\n\nb\n\nc\n", "c\n"), ("a\r\n\r\nb\r\n", "a\r\n\r\nx\r\n\r\nb\r\n"),
    ("- a\n- b\n", "- a\n- a\n- b\n- b\n"), ("## A\n\nx\n\n## C\n\nx\n", "## A\n\nx\n\n## B\n\nx\n\n## C\n\nx\n")])
@pytest.mark.parametrize("fine", [False, True])
def test_all_the_bits_together_always_give_the_new_readme(before, after, fine):
    found = readme.bits(before, after, fine)
    assert readme.apply(before, found, range(len(found))) == after and readme.apply(before, found, ()) == before


def test_each_part_gets_the_bits_that_name_its_files_and_the_last_one_ends_with_the_whole_readme():
    parts = [part("src/alpha.py", "tests/test_alpha.py"), part("src/beta.py")]
    assert share(parts) == []
    one, two = parts
    assert "alpha sorts" in one["readme"] and "beta" not in one["readme"] and two["readme"] == AFTER
    assert one["files"] == ["README.md", "src/alpha.py", "tests/test_alpha.py"] and one["count"] == 3 and one["bytes"] > 100


def test_a_part_the_readme_does_not_name_still_gets_a_bit():
    parts = [part("src/one.py"), part("src/two.py"), part("src/three.py")]
    assert share(parts) == [] and all("readme" in one for one in parts)
    assert len({one["readme"] for one in parts}) == 3 and parts[-1]["readme"] == AFTER


def test_list_items_and_table_rows_are_cut_only_when_there_are_too_few_paragraphs():
    after = BEFORE + "\n- alpha sorts\n- beta prints\n  on one line\n- gamma stops\n"
    assert len(readme.bits(BEFORE, after)) == 1
    parts = [part("alpha.py"), part("beta.py"), part("gamma.py")]
    assert share(parts, after=after) == []
    assert parts[1]["readme"].endswith("\n- alpha sorts\n- beta prints\n  on one line\n") and parts[2]["readme"] == after
    table = "\n| file | does |\n|---|---|\n| alpha | sorts |\n| beta | prints |\n"
    assert ["".join(lines) for _, _, lines in readme.bits(BEFORE, BEFORE + table, fine=True)] == [
        "\n| file | does |\n|---|---|\n| alpha | sorts |\n", "| beta | prints |\n"]


@pytest.mark.parametrize("text", ["\n", "\nAlpha sorts the files.\n\nBeta prints them.\n\n", "\nUse alpha -- it sorts.\n\n"])
def test_a_tables_first_three_lines_stay_together_wherever_the_table_is(text):
    head, more = "| file | does |\n| :--- | ---: |\n| alpha | sorts |\n", ["| beta | prints |\n", "| gamma | stops |\n"]
    found = ["".join(lines) for _, _, lines in readme.bits(BEFORE, BEFORE + text + head + "".join(more), fine=True)]
    assert "".join(found) == text + head + "".join(more)
    assert found[-3].endswith(head) and found[-2:] == more


def test_rows_added_to_a_table_are_cut_apart_even_after_a_line_with_dashes():
    rows = ["| alpha | sorts -- fast |\n", "| beta | prints |\n", "| gamma | stops |\n"]
    table = BEFORE + "\n| file | does |\n|---|---|\n"
    assert ["".join(lines) for _, _, lines in readme.bits(table, table + "".join(rows), fine=True)] == rows


def test_a_readme_change_too_small_to_go_round_is_said_not_made_up():
    parts = [part("alpha.py"), part("beta.py")]
    notes = share(parts, after=BEFORE + "\nNow with beta.\n")
    assert "readme" not in parts[0] and parts[0]["files"] == ["alpha.py"] and "beta" in parts[1]["readme"]
    assert len(notes) == 1 and "alpha.py" in notes[0] and "no README.md change" in notes[0]


def test_bits_that_do_not_fit_go_to_a_later_part_or_to_one_of_their_own():
    after = BEFORE + "".join(f"\n## Part {n}\n\n{'alpha ' * 40}\n" for n in range(6))
    parts = [part("alpha.py", size=500), part("beta.py", size=500)]
    assert share(parts, after=after, limit=1000) == []
    assert len(parts) > 2 and all(one["bytes"] <= 1000 and not one["over"] for one in parts), [p["bytes"] for p in parts]
    assert parts[-1]["files"] == ["README.md"] and parts[-1]["readme"] == after


def test_room_is_kept_for_the_readme_but_never_more_than_a_third():
    assert readme.room(BEFORE, BEFORE, 5000, 1000) == 0
    assert 120 < readme.room(BEFORE, AFTER, 5000, 2000) <= 666
    assert readme.room("", "word " * 9000, 5000, 900) == 300
