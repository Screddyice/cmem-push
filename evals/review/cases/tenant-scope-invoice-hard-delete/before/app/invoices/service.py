"""Invoice operations used by the billing API handlers."""

from app.errors import Forbidden, NotFound


def get_invoice(db, user, invoice_id):
    row = db.fetch_one(
        "SELECT * FROM invoices WHERE id = ? AND org_id = ?",
        (invoice_id, user.org_id),
    )
    if row is None:
        raise NotFound("invoice")
    return row


def archive_invoice(db, user, invoice_id):
    invoice = get_invoice(db, user, invoice_id)
    db.execute(
        "UPDATE invoices SET archived = 1 WHERE id = ? AND org_id = ?",
        (invoice["id"], user.org_id),
    )
    return invoice
