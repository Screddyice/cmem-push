"""Run a subprocess and always get a Result back."""
import os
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


def run(cmd, cwd=None, input=None, timeout=None, env=None) -> Result:
    """Run cmd: a list of arguments, or a string for the shell. env is merged over the environment.

    A non-zero exit never raises. Without input the child reads an empty stdin.
    """
    shell = isinstance(cmd, str)
    stdin = {"input": input} if input is not None else {"stdin": subprocess.DEVNULL}
    try:
        done = subprocess.run(cmd, cwd=cwd, shell=shell, timeout=timeout, capture_output=True, text=True,
                              env={**os.environ, **env} if env else None, **stdin)
    except OSError as exc:
        return Result(127, "", str(exc), missing=True)
    except subprocess.TimeoutExpired:
        return Result(124, "", f"timed out after {timeout}s", timed_out=True)
    return Result(done.returncode, done.stdout, done.stderr, missing=shell and done.returncode == 127)
