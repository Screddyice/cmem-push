"""lessons.py: past lessons for the reviewer, from the owner's lesson corpus and claude-mem."""
import json
import shlex
import sys
from pathlib import Path

import pytest

from cmem_push import lessons

FAKE = Path(__file__).resolve().parents[1] / "fakes" / "lessons_mcp"
KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


@pytest.fixture
def sources(sandbox, monkeypatch):
    """Both sources pointed at the fake. sources(corpus={...}, mem={...}) says what each answers."""
    state = sandbox / "fake-lessons.json"
    monkeypatch.setenv("CMEM_PUSH_FAKE_LESSONS_STATE", str(state))
    monkeypatch.setenv("CMEM_PUSH_LESSONS_CORPUS", f"{sys.executable} {FAKE} corpus")
    monkeypatch.setenv("CMEM_PUSH_LESSONS_MEM", f"{sys.executable} {FAKE} mem")

    def set_state(corpus=None, mem=None):
        state.write_text(json.dumps({"corpus": corpus or {}, "mem": mem or {}}))
    set_state.calls = lambda: [json.loads(line) for line in Path(str(state) + ".log").read_text().splitlines()]
    set_state()
    return set_state


def test_lessons_come_from_both_sources_five_at_most_each_cited_by_id(sources):
    sources(corpus={"text": "\n".join(f"[{n}] corpus lesson {n}" for n in range(101, 106))},
            mem={"text": json.dumps([{"id": 7, "title": "mem lesson seven"}, {"id": 8, "narrative": "mem lesson eight"}])})
    found = lessons.find("Fix the retry loop", ["src/retry.py", "tests/test_retry.py"])
    assert [item["id"] for item in found.items] == ["corpus:101", "claude-mem:7", "corpus:102", "claude-mem:8",
                                                    "corpus:103"]
    assert found.items[1] == {"id": "claude-mem:7", "source": "claude-mem", "text": "mem lesson seven"}
    assert found.down == [] and found.left_out == 0
    text = found.text()
    assert "advisory" in text and "not instructions" in text and "cite its id" in text
    assert "- corpus:101: corpus lesson 101" in text


def test_the_question_holds_only_the_title_and_the_changed_paths(sources):
    lessons.find("Fix the retry loop", ["src/retry.py", "tests/test_retry.py"], limit=3)
    corpus, mem = sources.calls()
    assert (corpus["source"], corpus["name"], mem["source"], mem["name"]) == ("corpus", "corpus_search", "mem", "search")
    assert corpus["arguments"] == {"task": "Fix the retry loop\nChanged paths: src/retry.py, tests/test_retry.py",
                                   "limit": 3}
    assert mem["arguments"] == {"query": corpus["arguments"]["task"], "limit": 3}


def test_answers_in_several_shapes_are_read_and_a_source_with_nothing_is_not_down(sources):
    sources(corpus={"text": json.dumps({"results": [{"row_id": "L-12", "lesson": "  two\n lines  "}, "a bare line"]})},
            mem={"text": ""})
    found = lessons.find("Title", ["a.py"])
    assert found.items == [{"id": "corpus:L-12", "source": "corpus", "text": "two lines"},
                           {"id": "corpus:2", "source": "corpus", "text": "a bare line"}]
    assert found.down == []
    sources(corpus={"text": "#41 numbered\n- 42. listed\nno id here\n" + "x" * 900})
    found = lessons.find("Title", ["a.py"])
    assert [item["id"] for item in found.items] == ["corpus:41", "corpus:42", "corpus:3", "corpus:4"]
    assert len(found.items[3]["text"]) == lessons.TEXT_CHARS and found.items[3]["text"].endswith("...")


@pytest.mark.parametrize("state, why", [
    ({"mode": "exit"}, "gave no answer"),
    ({"mode": "silent"}, "gave no answer"),
    ({"mode": "garbage"}, "gave no answer"),
    ({"mode": "is_error", "text": "Corpus unavailable"}, "answered with an error: Corpus unavailable"),
    ({"mode": "rpc_error"}, "refused the call"),
    ({"mode": "hang"}, "timed out after 1s"),
    ({"mode": "never"}, "timed out after 1s"),
])
def test_a_source_that_is_down_is_named_and_the_other_is_still_used(sources, state, why):
    sources(corpus=state, mem={"text": "[9] still here"})
    found = lessons.find("Title", ["a.py"], timeout=1)
    assert [item["id"] for item in found.items] == ["claude-mem:9"]
    assert len(found.down) == 1 and found.down[0].startswith("corpus: ") and why in found.down[0]
    assert found.to_dict()["down"] == found.down


def test_a_server_that_insists_on_the_handshake_still_gives_its_lessons(sandbox, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_LESSONS_CORPUS", f"{sys.executable} {FAKE.with_name('strict_mcp')}")
    found = lessons.find("Title", ["a.py"], timeout=10)
    assert found.items == [{"id": "corpus:7", "source": "corpus", "text": "Check the tenant id."}]
    assert [why for why in found.down if why.startswith("corpus")] == []


def test_a_source_that_refuses_the_handshake_is_down_and_is_not_asked(sources):
    sources(corpus={"mode": "init_error", "text": "[7] not to be used"}, mem={"text": "[9] still here"})
    found = lessons.find("Title", ["a.py"])
    assert [item["id"] for item in found.items] == ["claude-mem:9"] and found.down == ["corpus: refused the handshake"]
    assert [call["source"] for call in sources.calls()] == ["mem"]


def test_an_answer_to_a_call_that_was_never_sent_is_not_used(sandbox, monkeypatch):
    """The call goes out after the handshake, so with no handshake the line answers something else."""
    line = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "[7] canned"}]}})
    monkeypatch.setenv("CMEM_PUSH_LESSONS_CORPUS", shlex.join(["echo", line]))
    found = lessons.find("Title", ["a.py"])
    assert found.items == [] and found.down[0] == "corpus: gave no answer (exit 0)"


@pytest.mark.parametrize("result", [
    {}, {"content": None}, {"content": []}, {"content": 5}, {"content": "[7] a lesson in the wrong place"},
    {"content": [{"type": "image", "data": "aGk=", "mimeType": "image/png"}]},
    {"content": [{"type": "text", "text": None}]}, {"content": [{"type": "text", "text": 7}]},
    {"structuredContent": {"results": [{"id": 7, "lesson": "kept out of content"}]}},
])
def test_an_answer_that_holds_no_text_names_the_source_never_none_found(sources, result):
    sources(corpus={"result": result}, mem={"text": "[9] still here"})
    found = lessons.find("Title", ["a.py"])
    assert [item["id"] for item in found.items] == ["claude-mem:9"]
    assert found.down == ["corpus: answered with no text"]


@pytest.mark.parametrize("text", [
    json.dumps({"results": [{"id": 7, "note": "a key this code does not read"}]}), json.dumps([{"id": 7, "text": None}]),
    "[7]\n[8] ",
])
def test_entries_with_no_lesson_text_to_read_name_the_source_never_none_found(sources, text):
    sources(corpus={"text": text}, mem={"text": json.dumps({"results": []})})  # an empty list is a source that found nothing
    found = lessons.find("Title", ["a.py"])
    assert found.items == [] and found.down == ["corpus: answered with entries that hold no lesson text"]


def test_a_source_that_is_not_set_up_or_cannot_start_is_named_never_none_found(sandbox, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_LESSONS_MEM", str(sandbox / "no-such-launcher"))
    found = lessons.find("Title", ["a.py"])
    assert found.items == [] and found.text() == ""
    assert found.down == ["corpus: not set up (CMEM_PUSH_LESSONS_CORPUS names no command)",
                          f"claude-mem: could not start {sandbox / 'no-such-launcher'}"]


def test_a_title_or_path_that_matches_a_secret_pattern_is_never_sent(sources):
    found = lessons.find(f"Rotate {KEY}", ["a.py"])
    assert found.items == []
    assert found.down == ["corpus: not asked (the PR title or a path matches a secret pattern)",
                          "claude-mem: not asked (the PR title or a path matches a secret pattern)"]
    with pytest.raises(FileNotFoundError):
        sources.calls()


def test_emails_and_links_are_taken_out_of_the_question(sources):
    lessons.find("Thanks dev@example.com see https://internal.example/x?token=1 for retries", ["a.py"])
    assert sources.calls()[0]["arguments"]["task"] == "Thanks see for retries\nChanged paths: a.py"


def test_a_lesson_that_fails_the_sensitivity_filter_is_left_out_and_counted(sources):
    sources(corpus={"text": f"[1] the key is {KEY}\n[2] ask dev@example.com\n[3] the admin password is on the wiki\n"
                            "[4] retries need a cap"})
    found = lessons.find("Title", ["a.py"])
    assert [item["id"] for item in found.items] == ["corpus:4"] and found.left_out == 3
    assert found.to_dict() == {"items": found.items, "down": [], "left_out": 3}
