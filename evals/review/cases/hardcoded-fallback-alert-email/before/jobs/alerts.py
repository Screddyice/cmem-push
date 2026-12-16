import logging

log = logging.getLogger(__name__)


def job_failed(job, error):
    log.error("job %s failed: %s", job.name, error)
