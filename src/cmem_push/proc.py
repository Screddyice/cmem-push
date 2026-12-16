"""Run a subprocess and always get a Result back."""
import os
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass

# Children running now, so halt() can stop the ones other threads started: Ctrl-C reaches only the main one.
_LIVE, _LIVE_LOCK, _HALTED = set(), threading.Lock(), threading.Event()

GRACE = 2     # seconds a command that was talked to gets to end by itself once its input is closed
PAUSE = 0.01  # seconds between two looks at what it has said


@dataclass(frozen=True)
class Result:
    code: int
    out: str
    err: str
    missing: bool = False  # there is no such binary (code 127); one that may not be run is code 126
    timed_out: bool = False  # the timeout ran out (code 124)

    @property
    def ok(self) -> bool:
        return self.code == 0


def _stop(child) -> None:
    """Kill the child and everything it started. They share a process group that only they are in."""
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except OSError:
        child.kill()


def halt() -> None:
    """Stop every command run() has running now, in any thread, and start no new one until resume().
    For Ctrl-C while lanes run: each lane is then at most one quick step from its end."""
    with _LIVE_LOCK:
        _HALTED.set()
        for child in list(_LIVE):
            if child.returncode is None:  # one already reaped may have handed its number on
                _stop(child)


def resume() -> None:
    _HALTED.clear()


def _text(raw) -> str:
    """Output as text, byte for byte: UTF-8 with bad bytes replaced, and line ends left as they were."""
    return (raw or b"").decode("utf-8", errors="replace")


def _bytes(text) -> bytes:
    return text.encode("utf-8", errors="replace")


def _talk(child, text, reply, out_file, deadline) -> None:
    """Send text, then whatever reply() answers to the output so far, until it answers None or the child ends."""
    pipe, left, seen = child.stdin.fileno(), _bytes(text), 0
    os.set_blocking(pipe, False)  # a child that does not read must not hold us past the deadline
    while child.poll() is None:
        size = os.fstat(out_file.fileno()).st_size
        if size > seen:
            seen = size
            more = reply(_text(os.pread(out_file.fileno(), size, 0)))  # pread: the child writes at the shared offset
            if more is None:
                return
            left += _bytes(more)
        try:
            left = left[os.write(pipe, left):] if left else left
        except BlockingIOError:
            pass
        except BrokenPipeError:  # it closed its input, but it may still answer
            left = b""
        if deadline is not None and time.monotonic() >= deadline:
            raise subprocess.TimeoutExpired(child.args, None)
        time.sleep(PAUSE)


def run(cmd, cwd=None, input=None, timeout=None, env=None, reply=None) -> Result:
    """Run cmd: a list of arguments, or a string for the shell. env is merged over the environment.

    A non-zero exit never raises. Without input the child reads an empty stdin. Output that is not
    UTF-8 is kept, with the bad bytes replaced, and line ends come back as the command wrote them.
    The child runs in its own session, so a timeout or Ctrl-C stops every process it started, and it
    cannot stop to ask a question on the terminal. run() returns when the command itself ends; a
    process it left running in the background is not waited for.

    With reply the command is talked to: input is sent first, and each time there is more output
    reply(all output so far) gives the text to send next, "" to go on waiting, or None when it has what
    it needs. Only then is the command's input closed, and it has GRACE seconds to end before it is stopped.
    Without input the command speaks first. An error raised in reply is the caller's: the command is
    stopped and the error is passed on.
    """
    shell = isinstance(cmd, str)
    if reply is not None and input is None:
        input = ""  # it is talked to, so it needs a pipe even with nothing to send yet
    # Output goes to files, not pipes: a pipe stays open while any process the command started holds it,
    # so a script that leaves a server running would never be seen to finish.
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        def said():
            out_file.seek(0), err_file.seek(0)
            return _text(out_file.read()), _text(err_file.read())

        try:
            with _LIVE_LOCK:  # a halt cannot fall between the check and the start
                if _HALTED.is_set():
                    return Result(130, "", "stopped: the run was interrupted, so this command was not started")
                child = subprocess.Popen(cmd, cwd=cwd, shell=shell,  # bytes: text mode would rewrite \r\n as \n
                                         stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
                                         stdout=out_file, stderr=err_file, start_new_session=True,
                                         env={**os.environ, **env} if env else None)
                _LIVE.add(child)
        except OSError as exc:
            if cwd is not None and not os.path.isdir(cwd):  # the folder is gone, not the binary
                return Result(126, "", f"cannot run in {cwd}: no such directory")
            if not isinstance(exc, FileNotFoundError):  # it is there, but it may not be run: not "missing"
                return Result(126, "", f"cannot run {cmd if shell else cmd[0]}: {exc.strerror or exc}")
            return Result(127, "", str(exc), missing=True)
        deadline = None if timeout is None else time.monotonic() + timeout
        with child:
            try:
                if reply is None:
                    child.communicate(None if input is None else _bytes(input), timeout=timeout)
                else:
                    _talk(child, input, reply, out_file, deadline)
                    child.stdin.close()
                    try:
                        child.wait(GRACE if deadline is None else max(0, min(GRACE, deadline - time.monotonic())))
                    except subprocess.TimeoutExpired:  # it has said what was asked of it, so this is no timeout
                        _stop(child)
                        child.wait()
            except subprocess.TimeoutExpired:
                _stop(child)
                out, err = said()  # what it said before the timeout often says why it hung
                told = err.rstrip("\n")
                return Result(124, out, f"{told}\n" * bool(told) + f"timed out after {timeout}s", timed_out=True)
            except BaseException:  # Ctrl-C reaches only this process, so pass it on by hand
                _stop(child)
                raise
            finally:
                with _LIVE_LOCK:
                    _LIVE.discard(child)
        out, err = said()
    return Result(child.returncode, out, err, missing=shell and child.returncode == 127 and "not found" in err.lower())  # the shell says so
