"""Helpers for honouring upstream rate limits."""

DEFAULT_WAIT_SECONDS = 30
MAX_WAIT_SECONDS = 600


def parse_retry_after(value):
    """Seconds to wait from a Retry-After header value."""
    if value is None:
        return DEFAULT_WAIT_SECONDS
    try:
        seconds = int(value.strip())
    except ValueError:
        return DEFAULT_WAIT_SECONDS
    return max(0, min(seconds, MAX_WAIT_SECONDS))
