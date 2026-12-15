import sys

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
