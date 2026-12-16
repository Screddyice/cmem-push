"""Runs queued background jobs one at a time."""

import logging
import time

log = logging.getLogger(__name__)


def run_job(job, handlers, metrics):
    handler = handlers[job.kind]
    started = time.monotonic()
    result = handler(job.payload)
    metrics.timing("jobs.duration", time.monotonic() - started, tags={"kind": job.kind})
    return result
