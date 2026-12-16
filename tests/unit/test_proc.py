import os
import subprocess
import sys
import threading
import time

import pytest

from cmem_push import proc


def py(code):
    return [sys.executable, "-c", code]


def test_non_zero_exit_is_returned_not_raised():
    result = proc.run(py("import sys; print('hi'); sys.stderr.write('oops'); sys.exit(3)"))
    assert (result.code, result.out, result.err) == (3, "hi\n", "oops")
    assert not result.ok and not result.missing and not result.timed_out


def test_success_is_ok():
    assert proc.run(py("print('fine')")).ok


def test_missing_binary_is_told_apart():
    result = proc.run(["/nonexistent/bin/tool", "--version"])
    assert result.missing and not result.timed_out and not result.ok
    assert result.code == 127 and "tool" in result.err


def test_timeout_is_told_apart():
    result = proc.run(py("import time; time.sleep(5)"), timeout=0.2)
    assert result.timed_out and not result.missing and not result.ok
    assert result.code == 124


def test_input_cwd_and_env_reach_the_child(tmp_path):
    code = "import os, sys; print(sys.stdin.read(), os.getcwd(), os.environ['CMEM_X'])"
    result = proc.run(py(code), cwd=tmp_path, input="typed", env={"CMEM_X": "from-env"})
    assert result.out.split() == ["typed", str(tmp_path.resolve()), "from-env"]


def test_without_input_stdin_is_empty_so_nothing_hangs():
    assert proc.run(py("import sys; print(repr(sys.stdin.read()))"), timeout=5).out == "''\n"


def test_a_string_command_runs_through_the_shell():
    assert proc.run("echo one && echo two").out == "one\ntwo\n"


def test_output_that_is_not_utf8_is_kept_not_raised():
    result = proc.run(py("import sys; sys.stdout.buffer.write(b'caf\\xe9 ok'); sys.stderr.buffer.write(b'\\xff')"))
    assert result.ok and result.out.startswith("caf") and result.out.endswith(" ok")
    assert result.err


def test_a_timeout_also_stops_what_the_command_started(tmp_path):
    late = tmp_path / "late"
    result = proc.run(f"(sleep 1; touch '{late}') & wait", timeout=0.2)
    assert result.timed_out and result.code == 124
    time.sleep(1.5)
    assert not late.exists(), "a process the command started outlived the timeout"


def test_a_working_directory_that_is_gone_is_not_a_missing_binary(tmp_path):
    result = proc.run(py("print('hi')"), cwd=tmp_path / "gone")
    assert not result.ok and not result.missing
    assert "no such directory" in result.err and "gone" in result.err


def test_the_child_never_reads_the_callers_stdin():
    """pytest hands tests an empty stdin, so the caller here is a process whose stdin has text in it."""
    code = ("import sys; from cmem_push import proc; "
            "print(proc.run([sys.executable, '-c', 'import sys; print(repr(sys.stdin.read()))']).out)")
    done = subprocess.run(py(code), input="for the caller only", capture_output=True, text=True, timeout=30,
                          env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    assert done.stdout.strip() == "''", done.stderr


def test_env_is_added_to_the_environment_not_put_in_its_place(monkeypatch):
    monkeypatch.setenv("CMEM_KEPT", "still-here")
    code = "import os; print(os.environ['CMEM_KEPT'], os.environ['CMEM_X'], 'PATH' in os.environ)"
    assert proc.run(py(code), env={"CMEM_X": "added"}).out.split() == ["still-here", "added", "True"]


def test_a_shell_command_that_does_not_exist_is_missing_too():
    result = proc.run("cmem-no-such-tool --version")
    assert result.missing and result.code == 127 and not result.ok
    assert not proc.run("exit 3").missing


def test_ctrl_c_stops_what_the_command_started(tmp_path, monkeypatch):
    late = tmp_path / "late"

    def interrupted(self, *args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        proc.run(f"(sleep 1; touch '{late}') & wait")
    time.sleep(1.5)
    assert not late.exists(), "a process the command started outlived Ctrl-C"


def test_a_timeout_keeps_what_the_command_had_already_said():
    result = proc.run(py("import sys, time; print('got this far', flush=True); "
                         "print('and warned', file=sys.stderr, flush=True); time.sleep(5)"), timeout=0.5)
    assert result.timed_out and result.code == 124
    assert "got this far" in result.out
    assert "and warned" in result.err and "timed out after 0.5s" in result.err


def test_a_shell_command_that_ran_and_exited_127_is_not_a_missing_binary():
    result = proc.run("exit 127")
    assert result.code == 127 and not result.missing


def test_line_ends_come_back_as_the_command_wrote_them():
    """A diff of a file with Windows line ends must still say so, or a gate reads lines that are not there."""
    result = proc.run(py("import sys; sys.stdout.buffer.write(b'one\\r\\ntwo\\rthree\\n'); "
                         "sys.stderr.buffer.write(b'warn\\r\\n')"))
    assert result.out == "one\r\ntwo\rthree\n"
    assert result.err == "warn\r\n"


def test_input_is_sent_as_utf8_and_not_rewritten():
    result = proc.run(py("import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"), input="grün\r\nzwei\n")
    assert result.out == "grün\r\nzwei\n"


def test_a_command_that_leaves_a_child_running_still_returns(tmp_path):
    """A deploy script may start a server and exit. Waiting for the server to close its output would never end."""
    box = {}
    worker = threading.Thread(target=lambda: box.update(result=proc.run("sleep 6 & echo started")), daemon=True)
    worker.start()
    worker.join(3)
    assert "result" in box, "run() was still waiting on the background child after 3 seconds"
    assert box["result"].ok and box["result"].out == "started\n"


def test_what_was_printed_before_a_timeout_is_kept_even_with_a_child_left_behind():
    result = proc.run("echo before; sleep 30 & sleep 30", timeout=1)
    assert result.timed_out and result.code == 124 and result.out == "before\n"


def test_input_that_cannot_be_encoded_is_sent_with_the_bad_character_replaced():
    """Text from an API can hold half of a surrogate pair. That is the caller's text, not a reason to crash."""
    result = proc.run([sys.executable, "-c", "import sys; print(len(sys.stdin.buffer.read()))"], input="a\ud800b")
    assert result.ok and result.out.strip() == "3"


def test_a_tool_that_is_there_but_may_not_be_run_is_not_reported_as_missing(tmp_path):
    tool = tmp_path / "tool"
    tool.write_text("#!/bin/sh\necho hi\n")
    tool.chmod(0o644)
    result = proc.run([str(tool)])
    assert result.code == 126 and not result.missing and not result.ok
    assert proc.run([str(tmp_path / "no-such-tool")]).missing


@pytest.mark.parametrize("name", ["CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_CONFIG_HOME", "GH_TOKEN", "GITHUB_TOKEN"])
def test_the_sandbox_hides_the_real_agent_folders_and_tokens(name):
    """These point outside the temp HOME, so a test could write into your own agent config or use your login."""
    assert name not in os.environ


# A server for reply=: it floods stderr, says hello, then echoes each line it is sent until its input closes.
ECHO = ("import sys; sys.stderr.write('x' * 1_000_000); print('hello', flush=True)\n"
        "for line in sys.stdin: print('got', line.strip(), flush=True)\n")


def one_question(out):
    """Ask once the first line is answered, and stop when the question is."""
    if "got question" in out:
        return None
    return "question\n" if out.endswith("got first\n") else ""


def test_with_reply_each_text_is_sent_only_after_the_output_it_answers():
    seen = []

    def reply(out):
        seen.append(out)
        return one_question(out)

    result = proc.run(py(ECHO), input="first\n", reply=reply, timeout=10)
    assert result.ok and result.out == "hello\ngot first\ngot question\n" and len(result.err) == 1_000_000
    assert "got question" not in "".join(seen[:-1]) and "got question" in seen[-1]


@pytest.mark.parametrize("code, size", [
    ("import time; time.sleep(30)", 1),            # never answers
    ("import time; time.sleep(30)", 1_000_000),    # never reads, so the text does not fit the pipe
    ("import sys, time; sys.stderr.write('x' * 1_000_000); sys.stdin.close(); time.sleep(30)", 1),
])
def test_with_reply_a_command_that_never_answers_is_stopped_at_the_time_limit(code, size):
    began = time.monotonic()
    result = proc.run(py(code), input="a" * size, reply=lambda out: "", timeout=0.5)
    assert result.timed_out and result.code == 124 and time.monotonic() - began < 5


def test_with_reply_a_command_that_ends_early_is_not_waited_for():
    result = proc.run(py("print('bye'); raise SystemExit(3)"), input="a\n", reply=lambda out: "", timeout=10)
    assert (result.code, result.out, result.timed_out) == (3, "bye\n", False)


def test_with_reply_an_answer_is_kept_when_the_command_does_not_end_by_itself(monkeypatch):
    monkeypatch.setattr(proc, "GRACE", 0.2)
    began = time.monotonic()
    result = proc.run(py("import time; print('answer', flush=True); time.sleep(30)"), input="a\n",
                      reply=lambda out: None, timeout=20)
    assert result.out == "answer\n" and not result.timed_out and time.monotonic() - began < 5


def test_a_halt_stops_a_command_that_is_being_talked_to():
    done = []
    thread = threading.Thread(target=lambda: done.append(
        proc.run(["sleep", "30"], input="a\n", reply=lambda out: "", timeout=30)))
    thread.start()
    time.sleep(0.3)
    proc.halt()
    try:
        thread.join(5)
        assert done and not done[0].ok and not done[0].timed_out
    finally:
        proc.resume()


def test_with_reply_and_no_input_a_command_that_speaks_first_is_answered():
    result = proc.run(py("print('hello', flush=True); print('got', input(), flush=True)"), timeout=10,
                      reply=lambda out: None if "got" in out else "question\n")
    assert result.ok and result.out == "hello\ngot question\n"


def test_with_reply_and_no_timeout_the_command_still_comes_back_as_a_result():
    assert proc.run(py(ECHO), input="first\n", reply=one_question).out.endswith("got question\n")
    assert proc.run(py("raise SystemExit(3)"), reply=lambda out: "").code == 3


def test_an_error_in_reply_is_the_callers_and_the_command_is_stopped_first(tmp_path):
    late = tmp_path / "late"

    def reply(out):
        raise ValueError("a bug in the caller")

    with pytest.raises(ValueError, match="a bug in the caller"):
        proc.run(f"echo hello; sleep 1; touch '{late}'", reply=reply, timeout=10)
    time.sleep(1.5)
    assert not late.exists(), "the command outlived the error"


def test_a_talk_is_one_process_for_every_question_and_is_stopped_at_the_end():
    with proc.Talk(py("import os, sys\nfor line in sys.stdin:\n    print(line.strip(), os.getpid(), flush=True)"), 10) as talk:
        assert talk.child is None, "nothing starts before the first question"
        said = [talk.ask(word) for word in ("one", "two", "x" * 200_000)]
        child = talk.child
    assert [result.out.split()[0] for result in said] == ["one", "two", "x" * 200_000] and all(result.ok for result in said)
    assert len({result.out.split()[1] for result in said}) == 1
    assert child.returncode is not None and child not in proc._LIVE


def test_a_talk_that_gets_no_answer_says_why_and_is_never_ok():
    with proc.Talk(["/nonexistent/bin/tool"], 1) as talk:
        assert talk.ask("a").missing and talk.ask("b").missing
    with proc.Talk(py("import sys, time\nsys.stderr.write('slow')\nsys.stderr.flush()\ntime.sleep(30)"), 0.5) as talk:
        hung = talk.ask("a")
        assert hung.timed_out and not hung.ok and "slow" in hung.err and "timed out" in hung.err
        assert not talk.ask("b").ok, "it was stopped, so it answers nothing more"
    with proc.Talk(py("print(input()); raise SystemExit(0)"), 10) as talk:
        assert talk.ask("a").out == "a"
        assert not talk.ask("b").ok, "it ended with exit 0, and that is still no answer"


def test_a_talk_is_stopped_when_the_block_fails():
    with pytest.raises(KeyError):
        with proc.Talk(py("while True: print(input()[::-1], flush=True)"), 10) as talk:
            assert talk.ask("abc").out == "cba"
            raise KeyError("the caller's own")
    assert talk.child.returncode is not None
