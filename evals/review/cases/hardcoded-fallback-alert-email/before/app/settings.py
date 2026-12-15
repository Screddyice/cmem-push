"""Runtime settings, read once at startup."""

import os


def _required(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} must be set")
    return value


DATABASE_URL = _required("DATABASE_URL")
SMTP_HOST = _required("SMTP_HOST")
SMTP_FROM = _required("SMTP_FROM")
JOB_TIMEOUT_SECONDS = int(os.environ.get("JOB_TIMEOUT_SECONDS", "300"))
