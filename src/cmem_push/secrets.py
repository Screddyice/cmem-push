"""The one secret pattern: text that may never be sent to a model or pass the `pr` diff gate.

Every module that sends text out (jev.py, jury.py, router.py) asks has_secret() first and refuses
on a match, before anything leaves the machine.
"""
import re

SECRET = re.compile(r"(AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{30,}|"
                    r"sk-[A-Za-z0-9_-]{24,}|xox[baprs]-[A-Za-z0-9-]{20,})")


def has_secret(text: str | None) -> bool:
    return bool(SECRET.search(text or ""))
