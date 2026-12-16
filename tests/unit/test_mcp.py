"""mcp.answer: which line of a server's output answers which request. The call itself is tested through
its two clients, in test_review_lessons.py and test_jev.py."""
import json

from cmem_push import mcp


def test_a_request_of_the_servers_own_with_the_same_number_is_not_the_answer():
    ours = {"jsonrpc": "2.0", "id": 2, "result": {"content": []}}
    out = "\n".join(["not json", "[2]", json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}), json.dumps(ours)])
    assert mcp.answer(out, 2) == ours
    assert mcp.answer(out, 1) is None


def test_an_answer_that_holds_a_unicode_line_separator_is_one_line():
    ours = {"jsonrpc": "2.0", "id": 2, "result": {"text": "one two\x85three"}}
    assert mcp.answer(json.dumps(ours, ensure_ascii=False) + "\n", 2) == ours


def test_a_line_nested_too_deep_to_read_is_skipped_not_a_crash():
    ours = {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert mcp.answer("[" * 200_000 + "\n" + json.dumps(ours), 2) == ours
