# cmem-push: contract for people and agents

project: cmem-push
org: Screddyice (personal). CI is GitHub Actions; there is no Crow pipeline for this repo yet.

CMEM PUSH takes a change from a branch to production through commands that work in any repo:
open the PR, review it adversarially, land it on staging, check staging against production,
promote. Each command is a `cmem-push <name>` subcommand and a user-wide skill of the same name
(`/cmem-pr`, `/cmem-review`, ...), so a person can type it or an agent can run it.

This file is the shared contract. If the code and this file disagree, fix one of them in the same PR.

## Ground rules

- Python 3.11+, standard library only at runtime. `pytest` is the only dev dependency.
- Test first. Write the test, watch it fail, then write the code. Every PR shows the real test output.
- Tests never touch the network or the real `gh`, `devin`, JEV or jury. They go through the env
  overrides below and the fakes in `tests/`.
- Fail loudly. A check that could not run exits 3 (blocked). It is never reported as a pass.
- No hardcoded person, org, repo, key or URL in `src/`. Everything comes from the repo, the config
  file or the environment.
- Branch flow: feature branch → PR into `staging` → promotion to `main` (production).
- Each PR does one thing, stays near 500 production lines or fewer, and updates `README.md`.

## Exit codes (every command)

| Code | Meaning |
|---|---|
| 0 | Done, all gates passed |
| 1 | A gate failed (failing test, blocking finding, score under the threshold, unsafe migration) |
| 2 | Usage or config error |
| 3 | Blocked: a required tool or check could not run |

Every command takes `--repo PATH` (default: the current directory) and `--json` (one JSON object on
stdout, human text on stderr).

## Environment overrides

| Variable | Default | Purpose |
|---|---|---|
| `CMEM_PUSH_HOME` | `~/.cmem-push` | State: ledgers, channel checkouts |
| `CMEM_PUSH_CHANNEL` | `dev` from a checkout, else the installed channel | `dev`, `staging` or `production` |
| `CMEM_PUSH_GH` | `gh` | GitHub CLI binary |
| `CMEM_PUSH_DEVIN` | newest Devin CLI found | Devin CLI binary |
| `CMEM_PUSH_JEV` | `~/.local/bin/jev-mcp` | JEV stdio MCP launcher |
| `CMEM_PUSH_JURY_MODULE` | `~/.local/lib/llmjury/provider_review_hook.py` | LLM Jury module (`ask_peer`, `PEER_STRENGTHS`, `chain`, `model_for`) |
| `CMEM_PUSH_JURY_PYTHON` | the `python` beside the `llmjury` path in `~/.config/llmjury/local-council.json` | Interpreter that can import the jury module |
| `CMEM_PUSH_ACTOR` | `gh api user` login, or `GITHUB_ACTOR` in CI | Who is running the command |

## Layout

```
src/cmem_push/
  cli.py            argparse entry; discovers every module in commands/ that defines register(subparsers)
  proc.py           run(cmd, cwd, input, timeout, env) -> Result(code, out, err); never raises on non-zero
  config.py         load(repo) -> Config: .cmem-push.json merged over detected defaults
  gitio.py          repo root, origin slug, branch, head sha, diff, worktrees
  gh.py             thin wrapper over the gh binary: PRs, checks, statuses, comments, permissions
  ledger.py         sqlite run ledger with numbered migrations
  report.py         Report dataclass shared by gates
  jev.py            JEV stdio client: decide(text, questions, context=None) -> answers | None
  jury.py           reviewers through the LLM Jury module, with a built-in Devin fallback. The jury
                    needs its own interpreter, so jury.py runs jury_bridge.py under it and talks JSON
                    over stdin and stdout; it never imports the jury in-process
  migrations/       NNNN_name.sql for the ledger
  commands/         one module per subcommand
skills/<name>/SKILL.md   one skill per command, plus the umbrella /cmem-push
templates/workflows/     workflow files that `cmem-push init` copies into another repo
tests/unit, tests/e2e    pytest; e2e drives the CLI against throwaway git repos and fake tools
```

## Shared interfaces

`report.Report`: `ok: bool`, `blocking: list[str]`, `warnings: list[str]`, `sections: dict[str, str]`,
`to_markdown() -> str`, `to_dict() -> dict`.

`preflight.run_preflight(config, from_ref, to_ref) -> Report` is what `promote` calls. `promote`
imports it lazily; if the import fails it exits 3.

Commit statuses (context names are fixed):

| Context | Set by | On | Success means |
|---|---|---|---|
| `cmem-push/review` | `review` | PR head SHA | No blocking finding and merge score at or above the threshold |
| `cmem-push/staging` | `stage` | `staging` head SHA | Staging checks and smoke passed after the merge |
| `cmem-push/preflight` | `preflight`, `promote` | `staging` head SHA | Staging can go to production |

The label `hold` on a PR keeps `stage` from merging it.

`stage` trusts a `cmem-push/review` status only when the account that created it has admin
permission on the repo or is listed in `review.trusted_reviewers`. Anyone with write access can
post a status, so the creator is checked, not just the context name. Known limit: on a free
private repo there is no branch protection, so a collaborator can still push straight to a
branch. The gates here govern what the pipeline merges, not what people push by hand.

Ledger table `runs(id, command, repo, branch, sha, started_at, duration_ms, outcome, detail_json)`.
`outcome` is `ok`, `failed` or `blocked`. Every command records one row, including failures.

## Commands

### `pr`: open the PR fast, with proof

1. Resolve repo, branch and base (`staging` when `origin/staging` exists, else the default branch).
2. Testing environment: a clean `git worktree` of the commit, so untracked local files cannot make a
   test pass. Run the configured `lint`, `test` and `e2e` commands there.
3. Red-first proof: run the changed tests against the base code. At least one must fail there and
   pass on the branch. Production code changed with no test change fails the gate unless
   `--no-tests-reason "<why>"` is given, which is recorded in the PR body.
4. Diff gates: size (35,000 bytes and 50 files by default, lockfiles and generated files excluded),
   secret patterns, debug residue, and `README.md` touched.
5. Push, then open the PR (`--draft` for unfinished work) with what/why/how-tested and the real
   test output. If a PR already exists, update it.
6. Record timings per step and print the total.

### `review`: adversarial review with a merge score

1. Skip a head SHA that already has a `cmem-push/review` status unless `--force`.
2. Route: one JEV `choice` picks the reviewer from the jury's available reviewers by their
   strengths. The author's own model family is never the reviewer. An unsure JEV answer
   (confidence under 0.80 or top-two gap under 0.20) keeps the jury's default order.
3. Review: the reviewer gets the PR text and diff with instructions to break it, and returns
   `{verdict, summary, findings}`. Findings start with `[blocking]` or `[minor]`.
4. Score: one JEV yes/no question, "is this safe to merge into staging?", answered from the PR text,
   check results and all findings so far. The probability of yes is the merge score.
5. Decide: a blocking finding fails. A score of 0.80 or more passes. Under 0.80, run one more
   adversarial review with the next reviewer (a different model) and score again, up to
   `review.max_rounds` (default 3). Still under 0.80 fails and asks for a person.
6. Publish: the `cmem-push/review` status, one PR comment listing reviewers, models, rounds, score
   and findings, and, when `review.hosted` is true, a `/devin review` comment for Devin's hosted
   review.

The score is computed once per round, on that round's new evidence. It is never rerun on unchanged
evidence to fish for a pass. A blocking finding is fixed with a new commit, and a new commit needs
a new review because the status is tied to the head SHA.

Jury bridge rules. `jury_bridge.py` uses only four names from the jury module: `ask_peer`, `chain`,
`model_for` and `outages`. It checks they exist when it starts and exits 3 if one is missing, so a
jury update can never turn into a silent wrong answer. It asks one reviewer per process (the jury
keeps per-run state in module globals), with a 200 second limit, and skips a reviewer the jury
lists as in an outage. The reviewer descriptions JEV chooses between come from `review.reviewers`
in the config (defaults ship in the code), not from text inside the jury. The jury accepts an
approval only with an empty findings list, so the review instructions must say: any finding, even
a minor one, means `changes_requested`.

Lessons (planned, separate PR): before the review, `lessons.py` asks the owner's lesson corpus and
claude-mem for past lessons that fit the change, using only the PR title and changed paths, never
the diff, after a sensitivity filter. Up to five go to the reviewer as advisory context, cited by
id. A source that is down is named in the PR comment; it never blocks the review and is never
reported as "none found".

JEV question shapes: `{"type": "choice", "criteria": {label: description}, "instructions": ...}`
answers `{choice, confidence, probabilities}`; `{"type": "noul", "criteria": {"true": ..., "false": ...},
"instructions": ...}` answers `{noul: <probability of true>}`. Text is capped at 29,000 characters.

JEV or every reviewer unavailable exits 3 and sets no success status. A diff that matches a secret
pattern is never sent to JEV or a reviewer. `--all` reviews every open PR into the base branch.

### `stage`: land ready PRs on staging

A PR is ready when it targets the base branch, is not a draft, has no `hold` label, is mergeable,
has at least one check and all checks green on its head SHA, and has a successful
`cmem-push/review` status on that same SHA. `stage` merges every ready PR, runs `deploy.staging`
and the staging smoke command, then sets `cmem-push/staging`. `--dry-run` lists what it would do
and why each skipped PR was skipped. CI runs this hourly.

### `preflight`: staging-to-production review

Answers three questions and writes a report: is the schema right, will the data migrate, and what
could fail.

- Migration set: every migration on the production ref is still present and unchanged on staging;
  new ones sort after the old ones.
- Rehearsal: build a database from the production ref's migrations (or take a consistent snapshot
  of the real production database with the sqlite backup API when one is configured, never a raw
  file copy), add seed data, turn foreign keys on, apply the pending migrations, and compare the
  result with a database built fresh from staging's migrations. Check row counts, integrity and
  foreign keys.
- Live drift, when database URLs are set: staging's live schema against the expected schema, and
  production's applied migrations against the production ref.
- Config: settings named in `.env.example` on staging that production does not declare.

Engines: `sqlite` in full; `postgres` through `psql` for the migration set and live drift.

### `promote`: staging to production

Requires `cmem-push/staging` success on the staging head and a passing preflight. It pins the
staging SHA that preflight checked, confirms production is an ancestor of it, and pushes that
exact SHA only if production is still where preflight saw it; if either branch moved, it stops.
It then tags `prod-<UTC timestamp>`, runs `deploy.production` and its
smoke command in the same run (a push made with the workflow token starts no other workflow),
backs up a configured sqlite production database before migrating it, and records the promotion. Nothing to promote is exit 0. A scheduled run goes
every 24 hours. A manual run (`--manual`) is allowed only when the actor has admin permission on
the repo. `--dry-run` reports without changing anything.

### `install`, `init`, `status`, `doctor`

- `install [--channel staging|production] [--dry-run] [--uninstall]`: user-wide. Keeps a checkout
  of the channel's branch under `CMEM_PUSH_HOME/channels/<channel>`, links every skill into each
  agent config directory that exists on the machine, puts `cmem-push` on the PATH, and migrates
  that channel's ledger. It never replaces a file or link it did not create.
- `init`: in another repo, writes a detected `.cmem-push.json` and the two workflow templates. It
  never overwrites.
- `status`: recent runs, how long PRs took to open, the last staging and production runs.
- `doctor`: which tools are present and signed in.

## Config: `.cmem-push.json` (every key optional)

```json
{
  "base": "staging",
  "production": "main",
  "commands": {"lint": "", "test": "", "e2e": ""},
  "limits": {"diff_bytes": 35000, "files": 50},
  "review": {"threshold": 0.8, "max_rounds": 3, "author": "claude", "hosted": true,
             "trusted_reviewers": [], "reviewers": {"devin": "<what this reviewer is good at>"}},
  "database": {"engine": "sqlite", "migrations": "migrations", "seed": "", "data_checks": [],
               "staging_url_env": "STAGING_DATABASE_URL", "production_url_env": "PRODUCTION_DATABASE_URL"},
  "deploy": {"staging": "", "production": "", "smoke": {"staging": "", "production": ""}}
}
```

## CI

- `ci.yml`: tests on every pull request and on pushes to `staging` and `main`.
- `to-staging.yml`: hourly, and on demand. Runs `stage`.
- `staging-to-production.yml`: every 24 hours, and on demand by an admin. Runs `promote`.

Scheduled workflows run from `main`, so both become active once they reach production.
