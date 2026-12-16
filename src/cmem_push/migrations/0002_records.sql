-- What the commands remember between runs. People are GitHub logins and reviewers are model
-- or tool names: no email address and no real name belongs in any column.

CREATE TABLE reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER REFERENCES runs (id),
    repo TEXT NOT NULL CHECK (repo <> ''),
    pr INTEGER NOT NULL CHECK (pr > 0),
    sha TEXT NOT NULL,
    round INTEGER NOT NULL DEFAULT 1 CHECK (round >= 1),
    reviewer TEXT NOT NULL CHECK (reviewer <> ''),
    model TEXT NOT NULL DEFAULT '',
    routed_by TEXT NOT NULL DEFAULT '',
    seconds REAL NOT NULL DEFAULT 0 CHECK (seconds >= 0),
    verdict TEXT NOT NULL DEFAULT '',
    blocking INTEGER NOT NULL DEFAULT 0 CHECK (blocking >= 0),
    minor INTEGER NOT NULL DEFAULT 0 CHECK (minor >= 0),
    score REAL CHECK (score BETWEEN 0 AND 1),
    cost REAL NOT NULL DEFAULT 0 CHECK (cost >= 0),
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX reviews_pr_idx ON reviews (repo, pr, id);
CREATE INDEX reviews_reviewer_idx ON reviews (reviewer, id);

CREATE TABLE findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id INTEGER NOT NULL REFERENCES reviews (id) ON DELETE CASCADE,
    severity TEXT NOT NULL CHECK (severity IN ('blocking', 'minor')),
    text TEXT NOT NULL CHECK (text <> ''),
    outcome TEXT NOT NULL DEFAULT 'open' CHECK (outcome IN ('open', 'fixed', 'dismissed')),
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX findings_review_idx ON findings (review_id, outcome);

CREATE TABLE pr_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER REFERENCES runs (id),
    repo TEXT NOT NULL CHECK (repo <> ''),
    pr INTEGER NOT NULL CHECK (pr > 0),
    sha TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL CHECK (action IN ('triaged', 'landed', 'closed', 'blocked', 'held', 'approved',
                                           'skipped', 'finished', 'incident')),
    verdict TEXT,
    confidence REAL CHECK (confidence BETWEEN 0 AND 1),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX pr_actions_pr_idx ON pr_actions (repo, pr, id);
CREATE INDEX pr_actions_action_idx ON pr_actions (repo, action, id);

CREATE TABLE resolutions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER REFERENCES runs (id),
    repo TEXT NOT NULL CHECK (repo <> ''),
    pr INTEGER CHECK (pr > 0),
    sha TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN ('merge', 'gaps', 'instructions')),
    attempt INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
    diagnoser TEXT NOT NULL DEFAULT '',
    solver TEXT NOT NULL DEFAULT '',
    seconds REAL NOT NULL DEFAULT 0 CHECK (seconds >= 0),
    verified INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0, 1)),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (pr IS NOT NULL OR kind = 'instructions')  -- only the instruction-file check has no PR
);
CREATE INDEX resolutions_repo_idx ON resolutions (repo, pr, id);

CREATE TABLE baselines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo TEXT NOT NULL CHECK (repo <> ''),
    sha TEXT NOT NULL CHECK (sha <> ''),
    command TEXT NOT NULL CHECK (command <> ''),
    failures_json TEXT NOT NULL DEFAULT '[]',
    seconds REAL NOT NULL DEFAULT 0 CHECK (seconds >= 0),
    created_at TEXT NOT NULL,
    UNIQUE (repo, sha, command)
);

CREATE TABLE eval_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    suite TEXT NOT NULL CHECK (suite <> ''),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    cases INTEGER NOT NULL CHECK (cases >= 0),
    reviewers TEXT NOT NULL DEFAULT '[]',  -- a JSON list of reviewer names
    jev_cost REAL CHECK (jev_cost >= 0)
);
CREATE INDEX eval_runs_suite_idx ON eval_runs (suite, id);

CREATE TABLE eval_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    eval_run_id INTEGER NOT NULL REFERENCES eval_runs (id) ON DELETE CASCADE,
    case_id TEXT NOT NULL CHECK (case_id <> ''),
    label TEXT NOT NULL CHECK (label <> ''),
    category TEXT NOT NULL DEFAULT '',
    reviewer TEXT NOT NULL CHECK (reviewer <> ''),
    model TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL DEFAULT '',
    named INTEGER CHECK (named IN (0, 1)),  -- JEV's answer: a finding names the seeded defect
    caught INTEGER CHECK (caught IN (0, 1)),
    evidence_match INTEGER CHECK (evidence_match IN (0, 1)),
    false_alarm INTEGER CHECK (false_alarm IN (0, 1)),
    noise INTEGER NOT NULL DEFAULT 0 CHECK (noise >= 0),
    score REAL CHECK (score BETWEEN 0 AND 1),
    seconds REAL NOT NULL DEFAULT 0 CHECK (seconds >= 0),
    error TEXT NOT NULL DEFAULT '',
    UNIQUE (eval_run_id, case_id, reviewer)
);
CREATE INDEX eval_results_reviewer_idx ON eval_results (reviewer, eval_run_id);
