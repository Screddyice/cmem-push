-- 0007: subscriptions. Shipped in release 2026.10.
CREATE TABLE subscriptions (
    id          INTEGER PRIMARY KEY,
    org_id      INTEGER NOT NULL REFERENCES orgs(id),
    plan        TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'active',
    created_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX subscriptions_org ON subscriptions(org_id);
