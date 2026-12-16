"""Run a subprocess and always get a Result back."""
import os
import signal
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    code: int
    out: str
    err: str
    missing: bool = False  # the binary could not be started (code 127)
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


def _text(raw) -> str:
    """Output as text, byte for byte: UTF-8 with bad bytes replaced, and line ends left as they were."""
    return (raw or b"").decode("utf-8", errors="replace")


def run(cmd, cwd=None, input=None, timeout=None, env=None) -> Result:
    """Run cmd: a list of arguments, or a string for the shell. env is merged over the environment.

    A non-zero exit never raises. Without input the child reads an empty stdin. Output that is not
    UTF-8 is kept, with the bad bytes replaced, and line ends come back as the command wrote them. The child runs in its own session, so a timeout or
    Ctrl-C stops every process it started, and it cannot stop to ask a question on the terminal.
    """
    shell = isinstance(cmd, str)
    try:
        child = subprocess.Popen(cmd, cwd=cwd, shell=shell,  # bytes: text mode would rewrite \r\n as \n
                                 stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                                 env={**os.environ, **env} if env else None)
    except OSError as exc:
        if cwd is not None and not os.path.isdir(cwd):  # the folder is gone, not the binary
            return Result(126, "", f"cannot run in {cwd}: no such directory")
        return Result(127, "", str(exc), missing=True)
    with child:
        try:
            out, err = map(_text, child.communicate(None if input is None else input.encode(), timeout=timeout))
        except subprocess.TimeoutExpired:
            _stop(child)
            try:  # what it said before the timeout often says why it hung
                out, err = map(_text, child.communicate(timeout=5))
            except (subprocess.TimeoutExpired, OSError, ValueError):
                out, err = "", ""
            said = (err or "").rstrip("\n")
            return Result(124, out or "", f"{said}\n" * bool(said) + f"timed out after {timeout}s", timed_out=True)
        except BaseException:  # Ctrl-C reaches only this process, so pass it on by hand
            _stop(child)
            raise
    return Result(child.returncode, out, err, missing=shell and child.returncode == 127 and "not found" in err.lower())  # the shell says so
