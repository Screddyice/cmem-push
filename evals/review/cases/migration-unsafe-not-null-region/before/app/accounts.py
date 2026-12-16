def create_account(db, org_id, name):
    cur = db.execute(
        "INSERT INTO accounts (org_id, name) VALUES (?, ?)",
        (org_id, name),
    )
    return cur.lastrowid
