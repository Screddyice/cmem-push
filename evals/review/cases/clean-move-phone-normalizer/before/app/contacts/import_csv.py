import csv

from app.signup.handlers import normalize_phone


def import_contacts(db, org_id, fh):
    count = 0
    for row in csv.DictReader(fh):
        db.execute(
            "INSERT INTO contacts (org_id, name, phone) VALUES (?, ?, ?)",
            (org_id, row["name"], normalize_phone(row.get("phone"))),
        )
        count += 1
    return count
