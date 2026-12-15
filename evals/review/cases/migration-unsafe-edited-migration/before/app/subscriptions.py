def start_subscription(db, org_id, plan):
    cur = db.execute(
        "INSERT INTO subscriptions (org_id, plan) VALUES (?, ?)",
        (org_id, plan),
    )
    return cur.lastrowid


def active_subscriptions(db, org_id):
    return db.execute(
        "SELECT id, plan, status FROM subscriptions WHERE org_id = ? AND status = 'active'",
        (org_id,),
    ).fetchall()
