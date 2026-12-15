"""Send webhook deliveries to customer endpoints."""

import logging

import httpx

log = logging.getLogger(__name__)
TIMEOUT_SECONDS = 10


def deliver(db, delivery):
    try:
        resp = httpx.post(delivery.url, json=delivery.payload, timeout=TIMEOUT_SECONDS)
        ok = resp.status_code < 300
    except httpx.HTTPError as exc:
        log.warning("delivery %s failed: %s", delivery.id, exc)
        ok = False
    db.execute(
        "UPDATE deliveries SET status = ? WHERE id = ? AND org_id = ?",
        ("delivered" if ok else "failed", delivery.id, delivery.org_id),
    )
    return ok
