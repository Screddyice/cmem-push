"""Export an organisation's customers to CSV."""

import csv

COLUMNS = ["id", "name", "email", "created_at"]


def fetch_all(db, org_id):
    return db.execute(
        "SELECT id, name, email, created_at FROM customers WHERE org_id = ? ORDER BY id",
        (org_id,),
    ).fetchall()


def export(db, org_id, out):
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    for row in fetch_all(db, org_id):
        writer.writerow(row)
