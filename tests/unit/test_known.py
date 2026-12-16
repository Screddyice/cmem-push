"""known.py: the harm of a confirmed finding is asked of JEV, and the issue that holds it when it goes out."""
from pathlib import Path

import pytest

from cmem_push import config, gh, jev, judging, known, reviewing
from fakes.model_fakes import fake_jev  # noqa: F401

SHA = "a" * 40
NONE = {"choice": "none", "confidence": 0.95, "probabilities": {"none": 0.95, "secret": 0.05}}
SERIOUS = {"choice": "data_loss", "confidence": 0.9, "probabilities": {"data_loss": 0.9, "none": 0.1}}
TEXT = "docs/list.md:3 the list is wrong"
def change(name, line):
    return f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-old\n+{line}\n"


DIFF = change("README.md", "a") + change("docs/list.md", "b")
KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def item(sandbox, text=TEXT, test="assert 'review' in built\n", state="confirmed", why="a test fails: test_list"):
    kept = sandbox / "proofs" / "x" / "1" / "tests" / "test_list.py"
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(test)
    return judging.Item("blocking", text, state=state, why=why, test=str(kept) if state == "confirmed" else "")


@pytest.fixture
def rule(git_repo):
    git_repo.git("config", "user.name", "Robin Example")
    return known.Rule(reviewing.Run(), git_repo.path, "staging", SHA, DIFF)


def weigh(rule, *items):
    rule.weigh(items)
    return items[0]


def test_jev_reads_the_finding_its_file_the_test_and_what_it_printed(rule, sandbox, fake_jev):
    fake_jev.set(answers={"harm": NONE}, cost=0.0004)
    found = weigh(rule, item(sandbox))
    call, = fake_jev.calls()
    question = call["questions"]["harm"]
    assert question["type"] == "choice" and set(question["criteria"]) == {
        "wrong_merge", "data_loss", "secret", "stops_release", "none", "needs_review"}
    for part in (TEXT, "FILE\ndocs/list.md", "assert 'review' in built", "a test fails: test_list"):
        assert part in call["state"]["text"]
    assert (rule.run.jev_calls, rule.run.jev_cost) == (1, 0.0004)
    assert not found.blocks and found.harm == "none of the harms that hold a release (JEV, 0.95)"
    assert found.known["text"] == TEXT and found.known["issue"] is None, "let through, and not filed yet"


@pytest.mark.parametrize("answer", [SERIOUS, {**NONE, "confidence": 0.7}, {**NONE, "choice": "needs_review"}, {"choice": 4}])
def test_a_harm_or_an_unsure_answer_leaves_it_blocking(rule, sandbox, fake_jev, answer):
    fake_jev.set(answers={"harm": answer})
    found = weigh(rule, item(sandbox))
    assert found.blocks and found.known is None and "JEV" in found.harm


def test_only_a_confirmed_blocking_finding_is_asked_about(rule, sandbox, fake_jev):
    others = [item(sandbox, state="unproven"), item(sandbox, state="disputed"), judging.Item("minor", "a typo")]
    rule.weigh(others)
    assert fake_jev.calls() == [] and [one.blocks for one in others] == [True, False, False]
    assert all(one.known is None for one in others)


def test_no_jev_is_blocked_and_the_call_is_counted(rule, sandbox, fake_jev):
    fake_jev.set(mode="exit")
    with pytest.raises(jev.JevError) as stop:
        weigh(rule, item(sandbox))
    assert stop.value.exit_code == 3 and rule.run.jev_calls == 1


@pytest.mark.parametrize("more", [{"text": f"{TEXT} {KEY}"}, {"test": f"key = '{KEY}'\n"}, {"why": f"printed {KEY}"}])
def test_a_secret_in_any_part_is_sent_nowhere_and_the_finding_holds(rule, sandbox, fake_jev, more):
    found = weigh(rule, item(sandbox, **more))
    assert found.blocks and found.known is None and fake_jev.calls() == []
    assert found.harm == "its harm was not asked: its text or its test matches the secret check"


def test_a_test_that_cannot_be_read_holds_it(rule, sandbox, fake_jev):
    found = item(sandbox)
    Path(found.test).unlink()
    assert weigh(rule, found).harm == "its harm was not asked: its test could not be read" and found.blocks


def test_a_test_too_long_for_jev_is_cut_and_a_finding_too_long_holds(rule, sandbox, fake_jev):
    fake_jev.set(answers={"harm": NONE})
    assert not weigh(rule, item(sandbox, test="é" * 50_000)).blocks
    sent = fake_jev.calls()[0]["state"]["text"]
    assert TEXT in sent and known.CUT in sent and "a test fails: test_list" in sent
    assert weigh(rule, item(sandbox, text="é" * 30_000)).harm.endswith("it is too long for JEV")
    assert len(fake_jev.calls()) == 1


def test_the_issue_says_what_where_and_how_and_names_nobody(rule, sandbox, fake_jev):
    fake_jev.set(answers={"harm": NONE})
    mac, linux = (f"/{home}/robin" for home in ("Users", "home"))
    test = (f"root = '{Path.home()}/code'\nother = '{mac}/x'\nthird = '{linux}/y'\n"
            "tree = '/private/var/folders/ab/cd/T/head'\n# Robin Example <robin@example.com>\n```\n@octo\n")
    entry = weigh(rule, item(sandbox, text=f"{TEXT} in {Path.home()}/code, says @octo", why="a test written by opus fails",
                             test=test)).known
    body = entry["body"]
    assert entry["title"] == "Known finding: docs/list.md:3 the list is wrong in ~/code, says @octo"
    assert f"<!-- cmem-push:known {entry['marker']} -->" in body and SHA in body and "`docs/list.md`" in body
    assert "tests/test_list.py" in body and "root = '~/code'" in body
    for private in (str(Path.home()), "robin", "Robin", "/private/", "opus"):
        assert private not in body and private not in entry["title"], private
    assert "\n````text\n" in body, "a fence longer than the one in the test, so nothing in it is read as markdown"


def test_the_marker_is_of_the_file_and_the_finding(rule, sandbox, fake_jev, git_repo):
    fake_jev.set(answers={"harm": NONE})
    later = known.Rule(reviewing.Run(), git_repo.path, "staging", "b" * 40, change("docs/list.md", "other"))
    one, same, other = (weigh(at, item(sandbox, text=text)).known["marker"] for at, text in (
        (rule, TEXT), (later, TEXT), (rule, TEXT + "!")))
    assert one == same != other, "the commit is not part of it"


def test_a_known_finding_stands_while_the_change_to_its_own_file_is_the_same(rule, sandbox, fake_jev):
    fake_jev.set(answers={"harm": NONE})
    named, loose = (weigh(rule, item(sandbox, text=text)).known for text in (TEXT, "the list is wrong"))
    assert (named["file"], loose["file"]) == ("docs/list.md", "")
    beside = change("README.md", "something else") + change("docs/list.md", "b")
    assert known.standing([named, loose], beside) == [named, loose], "another file of its piece may change"
    assert known.standing([named, loose], change("docs/list.md", "fixed")) == [loose]
    assert known.standing([named], change("README.md", "a")) == [], "the file is as production has it"


def entry(marker="a" * 16, **more):
    return {"marker": marker, "text": TEXT, "title": "Known finding: x", "body": f"<!-- cmem-push:known {marker} -->\nx",
            "answer": NONE, "why": "none", "issue": None, **more}


def issue(number, marker, association="OWNER", **more):
    return {"number": number, "body": f"<!-- cmem-push:known {marker} -->", "author_association": association, **more}


def test_a_finding_with_an_open_issue_is_not_filed_again(fake_gh):
    """Only an open issue counts, so one a closed issue held is filed again; a pull request is no issue, and
    an issue a stranger wrote in a public repo does not stand in for ours."""
    marks = [letter * 16 for letter in "abcd"]
    fake_gh.rule(r"^api repos/acme/widget/issues\?state=open&per_page=100 --paginate$", [
        issue(4, marks[0]), issue(5, marks[1], pull_request={}), issue(6, marks[2], "NONE"), {**issue(7, "x"), "body": None}])
    fake_gh.rule(r"(?s)^api repos/acme/widget/issues --method POST", {"number": 9})
    entries = [entry(mark) for mark in marks]
    known.look_up("acme/widget", entries)
    assert [one["issue"] for one in entries] == [4, None, None, None]
    known.file("acme/widget", entries)
    assert [one["issue"] for one in entries] == [4, 9, 9, 9]
    made = fake_gh.calls("--method POST")
    assert len(made) == 3 and "title=Known finding: x" in made[0]["argv"]
    assert f"body={entries[1]['body']}" in made[0]["argv"]


@pytest.mark.parametrize("answer", [{}, {"number": 0}, {"number": "9"}, {"number": True}, []])
def test_an_issue_github_gave_no_number_for_is_not_filed(fake_gh, answer):
    fake_gh.rule(r"(?s)^api repos/acme/widget/issues --method POST", answer)
    with pytest.raises(gh.GhError):
        known.file("acme/widget", [entry()])


def test_how_many_is_said_first_and_the_numbers_are_never_cut_in_the_middle():
    assert known.count([entry(issue=12)]) == "1 known finding (#12)"
    assert known.count([entry(issue=12), entry(issue=None)]) == "2 known findings (#12, 1 not filed)"
    said = known.count([entry(issue=n) for n in range(1000, 1040)])
    assert said.startswith("40 known findings (#1000 #1001 ") and said.endswith(" more)") and len(said) < 110


def test_the_certainty_is_the_one_jev_is_read_with_everywhere():
    assert known.SURE == jev.settled.__defaults__[0] == config.DEFAULTS["review"]["threshold"]
