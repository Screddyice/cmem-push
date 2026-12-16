"""Nightly job: copy metered usage into the billing ledger for each account."""

import logging

from billing import ledger
from clients import metering

log = logging.getLogger(__name__)


def fetch_usage(account_id, period):
    return metering.get_usage(account_id, period.start, period.end, timeout=10)


def sync_account(db, account, period):
    events = fetch_usage(account.id, period)
    total = sum(e["quantity"] for e in events)
    ledger.record_usage(db, account.id, period, total)
    ledger.mark_period_synced(db, account.id, period)
    return total


def run(db, accounts, period):
    for account in accounts:
        sync_account(db, account, period)
