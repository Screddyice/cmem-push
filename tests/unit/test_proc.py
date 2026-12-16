import os
import subprocess
import sys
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
    import threading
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
