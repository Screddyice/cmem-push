# cmem-push: contract for people and agents

project: cmem-push
org: Screddyice (personal). CI is GitHub Actions on GitHub-hosted runners. The owner decided on
16 December 2026 that this repo skips self-hosted CI: no Crow pipeline (`.woodpecker.yaml`) and no
self-hosted runner label in its workflows.

CMEM PUSH takes a change from a branch to production through commands that work in any repo:
open the PR, review it adversarially, land it on staging, check staging against production,
promote. Each command is a `cmem-push <name>` subcommand and a user-wide skill of the same name
(`/cmem-pr`, `/cmem-review`, ...), so a person can type it or an agent can run it.

It is built for Claude Mem (`thedotmack/claude-mem`) and kept generic. The first half of this file
is the base of each command. "Version 2: built for Claude Mem" below adds `triage`, `resolve`, repo
rules, the database rehearsal and the commands that measure the pipeline (`eval`, `bench`,
`policy`). Claude Mem is why version 2 exists, not where it stops: a section named "`<command>` in
version 2" is part of that command's contract in every repo. Only the values in
`recipes/claude-mem/` belong to Claude Mem.

This file is the shared contract. If the code and this file disagree, fix one of them in the same PR.

## Ground rules

- Python 3.11+, standard library only at runtime. One part is TypeScript: the decision whether a commit or
  pull request may move on, and what a triage opinion comes to (`decide/`), because its types rule out wrong states a review would have to find.
  Node runs it as it is, with no build step and no package: 22.18 or newer in the 22 line, or 23.6 and later.
  `pytest` and a pinned `typescript` (the type check) are the only dev dependencies.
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

Progress lines go to stderr only, through `progress.say`: a clock time and a few words when a step starts
and ends, a reviewer is asked (and which piece of how many), a blocking finding is put to the proof, or a
configured command starts outside a step. A progress line holds names, counts and numbers, never text from
a model, a pull request, a finding or a file.

## Environment overrides

| Variable | Default | Purpose |
|---|---|---|
| `CMEM_PUSH_HOME` | `~/.cmem-push` | State: ledgers, channel checkouts |
| `CMEM_PUSH_CHANNEL` | `dev` from a checkout, else the installed channel | `dev`, `staging` or `production` |
| `CMEM_PUSH_GH` | `gh` | GitHub CLI binary |
| `CMEM_PUSH_NODE` | `node` | Node, which runs the decision in `decide/` |
| `CMEM_PUSH_DEVIN` | `devin` on the `PATH` | Devin CLI binary: a path, or a name on the `PATH` |
| `CMEM_PUSH_JEV` | `~/.local/bin/jev-mcp` | JEV stdio MCP launcher |
| `CMEM_PUSH_JURY_MODULE` | `~/.local/lib/llmjury/provider_review_hook.py` | LLM Jury module (see "Jury bridge rules" for the names it must have) |
| `CMEM_PUSH_JURY_PYTHON` | the `python` beside the `llmjury` path in `~/.config/llmjury/local-council.json` | Interpreter that can import the jury module |
| `CMEM_PUSH_ACTOR` | `GITHUB_ACTOR` in CI, else the `gh` login | Who is running the command |
| `CMEM_PUSH_ROUTER` | `route-model` on the `PATH`, else `~/.local/bin/route-model` | Model router for `resolve`, the proof of a blocking finding and the split order |
| `CMEM_PUSH_AVAILABILITY` | `~/.local/state/model-routing/availability.json` | The router's availability file; a model it marks out is skipped for the run |
| `CMEM_PUSH_LESSONS_CORPUS` | unset: the source is reported as not set up | Command line that starts the lesson corpus MCP server (tool `corpus_search`) |
| `CMEM_PUSH_LESSONS_MEM` | unset: the source is reported as not set up | Command line that starts the claude-mem MCP server (tool `search`) |
| `CMEM_PUSH_LESSONS_PRIVATE` | unset | Words such as client names, separated by commas; a lesson that holds one is left out and counted |
| `CMEM_PUSH_PSQL` | `psql` | `psql` binary for the `postgres` engine |
| `CMEM_PUSH_PROVE_FORKS` | unset | `1` lets this machine run a fork's code to prove a blocking finding; otherwise that finding stays unproven and blocks |
| `CMEM_PUSH_SCHEDULED` | unset | `1` marks a run a schedule started (the hourly review sets it); recorded as `scheduled`, never a permission |
| `CMEM_PUSH_BIN` | `~/.local/bin` | Folder `install` writes the `cmem-push` launcher into |
| `CMEM_PUSH_AGENT_DIRS` | unset | More agent config folders for `install` to link skills into, separated like `PATH`; added to `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and the usual folders under home |
| `CMEM_PUSH_LAUNCHCTL` | `launchctl` | `launchctl` binary for `install --schedule` on macOS |
| `CMEM_PUSH_SYSTEMCTL` | `systemctl` | `systemctl` binary for `install --schedule` on Linux (run with `--user`) |
| `CMEM_PUSH_DB` | not read: `preflight` sets it | The scratch database file the `app` engine's `rehearse` commands open; never a real database |

## Layout

```
src/cmem_push/
  cli.py            argparse entry; discovers every module in commands/ that defines register(subparsers)
  proc.py           run(cmd, cwd, input, timeout, env, reply) -> Result(code, out, err); never raises on non-zero
  config.py         load(repo) -> Config: .cmem-push.json merged over detected defaults
  gitio.py          repo root, origin slug, branch, head sha, diff, worktrees
  gh.py             thin wrapper over the gh binary: PRs, checks, statuses, comments, permissions
  ledger.py         sqlite run ledger with numbered migrations
  report.py         Report dataclass shared by gates
  mcp.py            one tool call to an MCP server over stdio: handshake first, then the call
  jev.py            JEV stdio client: decide(text, questions, context=None) -> answers | None
  jury.py           reviewers through the LLM Jury module (no jury on the machine is exit 3). The jury
                    needs its own interpreter, so jury.py runs jury_bridge.py under it and talks JSON
                    over stdin and stdout; it never imports the jury in-process
  decide/           the decision in TypeScript: facts.mts (the types that carry the rules), parse.mts (JSON
                    to typed facts; a wrong shape is an error), decide.mts (every reason), triage.mts (what
                    a reviewer's opinion and JEV's answer come to), release.mts (which confirmed findings hold
                    a release), main.mts
  decision.py       sends the facts of a whole run to decide/ as one JSON object on stdin, in one Node
                    process, and checks the answer. No Node, an old one, a crash, a timeout or an odd
                    answer is exit 3, never "no reasons". conversation() keeps one process open for the
                    rounds of one triage verdict (`proc.Talk`)
  workflows.py      GitHub Actions runs on a commit: leaves out our own scheduled jobs, starts CI
  migrations/       NNNN_name.sql for the ledger
  commands/         one module per subcommand
skills/<name>/SKILL.md   one skill per command, plus the umbrella /cmem-push
templates/workflows/     workflow files that `cmem-push init` copies into another repo
tests/types/wrong.mts    code that must not compile, one line for each rule the types carry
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
| `cmem-push/size` | `pr --check` | PR head SHA | The size gate passed (the other diff gates still set the exit code) |
| `cmem-push/integration` | `preflight --review` | `staging` head SHA | The combined review of production to staging passed; its text counts the known findings and names their issues |

The label `hold` on a PR keeps `stage` from merging it.

What the checks, the statuses and GitHub's own facts say about a commit or pull request is decided in
`decide/`, asked through `decision.py` (`staging.judge`, `staging.status_on`), and nowhere else. Python
reads those facts and who set each status (`staging.Trust`). The version 2 rules (`rules.py`), the order of
a stack, incidents and preflight are still Python. All open pull requests go to one Node process.
`decide/triage.mts` decides whether a triage opinion settles the verdict (step 4 of `triage`), and
`decide/release.mts` which confirmed findings hold a release (see `preflight --review`).

`stage` trusts a `cmem-push/review` status only when the account that created it has admin
permission on the repo or is listed in `review.trusted_reviewers`. Anyone with write access can
post a status, so the creator is checked, not just the context name. Known limit: on a free
private repo there is no branch protection, so a collaborator can still push straight to a
branch. The gates here govern what the pipeline merges, not what people push by hand.

`stage.ci_account` (default `""`: nobody) is the account CI sets statuses as; `init` writes
`"github-actions[bot]"` when it writes the workflows. A status whose creator login, as GitHub reports
it, is that account is trusted for `cmem-push/staging`, `cmem-push/preflight` and `cmem-push/size`
only, and never for `cmem-push/review` or `cmem-push/integration`, whatever else is true of the
account (`staging.Trust`). That lets the hourly `stage` and the daily `promote` run unattended. The
trade: anyone who can run a workflow can set those three statuses, no more than a collaborator can do
by pushing to a branch on a repo without branch protection.

Ledger table `runs(id, command, repo, branch, sha, started_at, duration_ms, outcome, detail_json)`.
`outcome` is `ok`, `failed` or `blocked`. Every command records one row, including failures.
Every row's detail has `scheduled`, set in one place (`cli.py`): true when `CMEM_PUSH_SCHEDULED=1`
or `GITHUB_EVENT_NAME=schedule`. It is a fact for `bench`, never a permission.

## Commands

### `pr`: open the PR fast, with proof

1. Resolve repo, branch and base (`--base`, else the base of the branch's open PR, else `base` from the
   config, else `staging` when `origin/staging` exists, else the default branch), and fetch the base.
2. Diff gates: size (35,000 bytes and 50 files by default, lockfiles and generated files excluded;
   over it the change is split, and only `--no-split` or `--check` makes size a failure),
   secret patterns, debug residue, and `README.md` touched. Any other failed gate ends the
   run before step 3.
3. Testing environment: a clean `git worktree` of the commit, so untracked local files cannot make a
   test pass. Run the configured `lint`, `typecheck`, `test` and `e2e` commands there.
4. Red-first proof: run the changed tests against the base code. At least one must fail there and
   pass on the branch. A non-zero exit alone is not the proof, because the runner may have stopped before
   any test: a new failure must have a name, or the same run must pass without the changed tests on a
   base that has an older test. When neither holds the proof is blocked (exit 3). Production code
   changed with no test change fails the gate, before step 3 runs, unless `--no-tests-reason "<why>"` is
   given, which is recorded in the PR body.
5. Push, then open the PR (`--draft` for unfinished work) with what/why/how-tested and the real
   test output. If a PR already exists, update it. `--title`, `--what` and `--why` replace the text
   taken from the commits; `--base` names another base.
6. Record timings per step and print the total.

### `review`: adversarial review with a merge score

1. Skip a head SHA that already has a `cmem-push/review` status unless `--force`. With `--all --force`
   a head whose blocking or parked status is not settled keeps it and is not reviewed again; name the
   pull request to review such a head. Only a status whose
   creator `stage` would trust counts (an admin, or a login in `review.trusted_reviewers`); a head with
   only an untrusted one is reviewed, and the note names whose status was not counted.
2. Route: one JEV `choice` picks the reviewer from the jury's available reviewers by their
   strengths. The author's own model family is never the reviewer. When the author's family
   is not known, only the author itself is left out, and the run's notes say so. An unsure JEV answer
   (confidence under 0.80 or top-two gap under 0.20) keeps the jury's default order.
3. Review: the reviewer gets the PR text and diff with instructions to break it, and returns
   `{verdict, summary, findings}`. Findings start with `[blocking]` or `[minor]`.
4. Score: one JEV yes/no question, "is this safe to merge into staging?", answered from the PR text,
   check results and all findings so far. The probability of yes is the merge score.
5. Decide: a blocking finding that is not disputed fails (see "Nothing waits"). A score of 0.80 or more passes. With
   `review.calibration` set (`[raw score, probability]` points, raw scores strictly rising, probabilities
   not falling, all from 0 to 1), the raw score is first turned into the probability of the highest point
   at or under it (0 under the first point), and that is what is compared; the comment, the status
   description and the ledger carry both numbers. `calibration.py` is the one place that turns a stored
   raw score into the compared number, and every reader of a stored score against the threshold (a
   remembered verdict, a kept piece, `bench`, `policy`) uses it. Unset, nothing changes. Under 0.80, run one more
   adversarial review with the next reviewer (a different model) and score again, up to
   `review.max_rounds` (default 3). Still under 0.80 fails, and the PR is parked ("Nothing waits").
6. Publish: the `cmem-push/review` status, one PR comment listing reviewers, models, rounds, score
   and findings, and, when `review.hosted` is true, a `/devin review` comment for Devin's hosted
   review.

The score is computed once per round, on that round's new evidence. It is never rerun on unchanged
evidence to fish for a pass. A blocking finding is fixed with a new commit. The status is tied to
the head SHA, so a new commit needs a new status: from a new review, or from a pass carried over
because the PR's own changes are the same ("Nothing waits").

Jury bridge rules. `jury_bridge.py` uses only four names from the jury module: `ask_peer`, `chain`,
`model_for` and `outages`. It checks they exist when it starts and exits 3 if one is missing, so a
jury update can never turn into a silent wrong answer. It asks one reviewer per process (the jury
keeps per-run state in module globals), with a 200 second limit, and skips a reviewer the jury
lists as in an outage. jury.py sends that limit in the ask and stops the process a little after it.
When the jury has a module-level `run` with a `timeout` keyword (another optional name), the bridge
wraps it for that process: a call with a timeout of 60 seconds or more (a model call; git helpers
use less) gets the caller's limit when it is longer, and nothing else changes, so a limit is never
lowered. The answer's `time_limit` says `caller` when that `run` was wrapped (also with a caller's
limit shorter than the jury's, which the caller enforces by stopping the process) and `jury` when
there was nothing to wrap; then the jury's own shorter limits applied and the run's notes say so once. Codex and Claude run through the jury's own delegator classes,
so their limits are not changed. A missing `limit` means the jury's limits; a bad one is exit 2. The reviewer descriptions JEV chooses between come from `review.reviewers`
in the config (defaults ship in the code), not from text inside the jury. The jury accepts an
approval only with an empty findings list, so the review instructions must say: any finding, even
a minor one, means `changes_requested`. The bridge may also read one optional fifth name, the
jury's `FAILURE` note, for the reason an ask failed: it clears the note before asking, accepts
only a string, and treats a missing note as a plain failure. Without it a usage-limit error and a
broken reply look the same and the skip rule cannot work.

Repo rules, threads already on the PR, past lessons, the reviewer order and the records each round
writes are in "`review` in version 2" below. They are part of `review` in every repo, not only in
Claude Mem.

JEV question shapes: `{"type": "choice", "criteria": {label: description}, "instructions": ...}`
answers `{choice, confidence, probabilities}`; `{"type": "noul", "criteria": {"true": ..., "false": ...},
"instructions": ...}` answers `{noul: <probability of true>}`. Text is capped at 29,000 characters.

JEV or every reviewer unavailable exits 3 and sets no success status. A diff that matches a secret
pattern is never sent to JEV or a reviewer. `--all` reviews every open PR into the base branch,
and into production in the two-branch model.

### `stage`: land ready PRs on staging

A PR is ready when it targets the base branch (or production, see "`stage` in version 2"), is not a draft, has no `hold` label, is mergeable,
has at least one check and all checks green on its head SHA, and has a successful
`cmem-push/review` status on that same SHA. A draft of ours counts as not a draft: a branch of this
repo named `<branch>-part-<k>` (k of 2 or more) whose description holds `pr`'s block, which `pr --split`
left a draft only because the part under it had not landed (`staging.split_draft`). `stage` marks it
ready for review right before it lands it, bottom of a stack first, and `review --all` reviews it. A
fork's draft, a draft with `hold`, a part 1 and a draft a person opened stay drafts. `stage` merges every ready PR, runs `deploy.staging`
and the staging smoke command, then sets `cmem-push/staging`. `--dry-run` lists what it would do
and why each skipped PR was skipped. CI runs this hourly. When the base tip has no run of
`stage.ci_workflow` (a merge with a workflow's own token starts none), `stage` starts one; a start
that fails is exit 3, and with the key empty it says so and guesses nothing. A merge GitHub refuses
because the token may not change workflow files is a skip that names it. `--close-incident N --why "..."`
is the way out of an incident whose cause will not go away: an admin closes it, the reason goes in the ledger,
and nothing else is done.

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

`--from REF --to REF` checks one ref against another: nothing is fetched and no status is set.
`--no-publish` sets no status. `--out FILE` also writes the report to a file.

`preflight --review` is the combined review in place of the checks (`integration.py`). It pins the
staging and production SHAs, reviews the production-to-staging diff once through the code `review`
uses (`routing.route`, so never the author's model family; `judging.judge`, with each blocking
finding put to `proving.Prover` before it blocks; the merge score asked into production), and sets
`cmem-push/integration` on the staging SHA it read and on no other. A diff that matches a secret
pattern goes to no model and fails. No reviewer or no score is exit 3 and sets no status. It takes
no `--pr`, `--from` or `--to`; `--no-publish` reviews and sets nothing. It needs models, so CI never
runs it.

A diff cut into pieces is reviewed piece by piece, and the run's ledger row keeps which pieces
passed, by piece digest (`detail.piece_passes`, a preflight row of this repo), also when the review
as a whole fails. A later `preflight --review` of the same repo does not send a piece whose digest
passed before (`remembered.combined_passes`); a piece whose change differs in any line is asked again.
Nothing is kept from a run that was blocked before its verdict (one blocked after it, because an issue
could not be filed or the status not set, keeps its pieces and known findings), from a diff no model was sent, or for a piece with a blocking
finding that was confirmed or not disproven. Pull request reviews keep theirs in review rows, so
neither reads the other's. The report and `--json` give `pieces`: `total`, `asked` and `carried`.
`--force` (only with `--review`) carries nothing and asks about every piece.

What holds a release. With `promote.hold_on` `"any"` (the default) every confirmed or unproven blocking
finding fails the combined review. With `"serious"` a confirmed finding fails it only when it could
merge or promote something it should not, lose or overwrite data, expose a secret, or stop a release
command (`stage`, `preflight`, `promote`, `install`) from working. Any other confirmed finding becomes a
GitHub issue and the release goes ahead with it. The review of one pull request never reads this setting.

- The harm is one JEV `choice` (`known.QUESTION`) on the finding, its file, the proof test and what the test
  run showed. A harm, `needs_review`, an answer under the 0.80 and 0.20 certainty rule, an odd answer, and a
  finding that was not asked about (it matches the secret check, or is too long) all hold. No JEV is exit 3.
- `decide/release.mts` decides. A finding let through has to carry JEV's answer and an issue number; an
  unproven one has no way through. The score is asked with the known finding in view, and has to pass.
- The issue is filed before the success status is set (`integration.settle`): what is wrong, the test, the
  commit, and a marker with a hash of file and finding. An open issue with that marker from an owner, member
  or collaborator is used again; a closed one is not. When filing fails the run is exit 3 and sets no status.
  A review that fails files nothing, and neither does `--no-publish`, which says what it would file.
- A piece whose only confirmed findings were let through counts as passed with its real score, so it is
  carried like any other. The ledger row keeps the findings (`detail.known_findings`), each with a digest of
  the change to the file it names. While that change is the same, the finding counts in every later review,
  also when its piece is asked again and the reviewer misses it. A change to that file or `--force` drops
  it. Under `"any"` nothing is carried while such a finding stands.
- The risk: a finding can be judged harmless and not be. The four harms are about code that releases code. In
  a repo that does something else, a broken feature is none of them and goes out as an issue.

### `promote`: staging to production

Requires `cmem-push/staging` success on the staging head and a passing preflight. It pins the
staging SHA that preflight checked, confirms production is an ancestor of it, and pushes that
exact SHA only if production is still where preflight saw it; if either branch moved, it stops.
It then tags `prod-<UTC timestamp>`, runs `deploy.production` and its
smoke command in the same run (a push made with the workflow token starts no other workflow),
backs up a configured sqlite production database before migrating it, and records the promotion. A
deploy or smoke command that fails after production moved is not rolled back: the promotion is
recorded as unfinished, and the next run on the same machine backs up and runs the production
commands again, even with nothing new to promote. Nothing to promote is exit 0. A scheduled run goes
every 24 hours. A manual run (`--manual`) is allowed only when the actor has admin permission on
the repo. `--dry-run` reports without changing anything.

### `install`, `init`, `status`, `doctor`

- `install [--channel staging|production] [--dry-run] [--source URL-or-path] [--uninstall]`:
  user-wide (default channel `production`). Keeps a checkout of the channel's branch under
  `CMEM_PUSH_HOME/channels/<channel>`, links every skill into each agent config directory that
  exists on the machine, writes the `cmem-push` launcher into `CMEM_PUSH_BIN`, and migrates that
  channel's ledger. It never replaces a file or link it did not create. A checkout is its own only
  while it carries the mark install left in its `.git` and follows the recorded origin: any other
  folder at that path is never updated (exit 3) or removed (listed as kept). `--uninstall` removes only
  what install made and still is as it left it, keeps the ledger, and turns that channel's
  schedules off first.
- `install --schedule --repo PATH` turns on the hourly review of that repo on this machine: a
  launchd agent on macOS, a systemd user timer on Linux (any other system is exit 3). It needs write
  access to the repo (exit 3 without it). Each run is `hourly.py`: `resolve --pr N --push` for the
  PRs `resolve --all --own` would take, then `review --all`. The timer runs the copy that set it up
  and gets `PATH`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and the `CMEM_PUSH_*` settings that name tools,
  never a token. The lessons commands go along too, always with `CMEM_PUSH_LESSONS_PRIVATE`, in a file only
  this user can read; the words are never printed. It keeps the values it was set up with, and says so. A
  schedule that cannot be loaded is removed again (exit 3). With `--dry-run` it
  says whether the schedule is on. `--unschedule --repo PATH` turns it off, stops a run that is
  going and removes its files. A file it did not write, or one edited since, is left alone (exit 3).
- `init`: in another repo, writes a detected `.cmem-push.json` and three workflow files
  (`to-staging.yml`, `staging-to-production.yml`, `pr-check.yml`). It never overwrites and never
  commits. `--no-workflows` writes the config only; `--recipe NAME` copies a recipe's config;
  `--branches` says which branch model the repo is in and writes nothing; `--tool-repo` and
  `--tool-ref` name where the workflows fetch the tool from.
- `status`: recent runs, how long PRs took to open, the last staging and production runs, and the
  parked PRs, which it asks GitHub for.
- `doctor`: which tools are present and signed in, and whether Node is new enough for `stage`, `promote` and
  `triage`.

## Config: `.cmem-push.json` (every key optional)

```json
{
  "base": "staging",
  "production": "main",
  "commands": {"lint": "", "test": "", "e2e": ""},
  "limits": {"diff_bytes": 35000, "files": 50},
  "review": {"threshold": 0.8, "max_rounds": 3, "author": "claude", "hosted": true,
             "trusted_reviewers": [], "reviewers": {"devin": "<what this reviewer is good at>"},
             "calibration": []},
  "database": {"engine": "sqlite", "migrations": "migrations", "seed": "", "data_checks": [],
               "staging_url_env": "STAGING_DATABASE_URL", "production_url_env": "PRODUCTION_DATABASE_URL"},
  "deploy": {"staging": "", "production": "", "smoke": {"staging": "", "production": ""}}
}
```

## CI

- `ci.yml`: tests and the type check on every pull request, on pushes to `staging` and `main`, and when
  `stage` starts it.
- `to-staging.yml`: hourly, and on demand. Runs `stage`.
- `staging-to-production.yml`: every 24 hours, and on demand by an admin. Runs `promote`.

Scheduled workflows run from `main`, so both become active once they reach production.

Their own runs are no check of the code. `stage` (the base tip and each PR) and `promote` read checks
through `workflows.checks_of_code`, which leaves out a GitHub Actions job only when its run is of one
of those two files and was started by `schedule` or `workflow_dispatch`, never by its name. A commit
with nothing else on it has no checks and is refused.

Both scheduled workflows restore `CMEM_PUSH_HOME` (the ledger) from the Actions cache first
(`actions/cache/restore`, key prefix `cmem-push-ledger-`, shared by both) and save it last with
`if: always()`. A restore that misses (the first run, an evicted cache) never fails the run; the run
warns that the ledger started empty. A restore that errors stops the job before the command runs, and
that run saves nothing, so an empty ledger never replaces the good one. The cache actions report some
errors as a plain miss or a warning, so neither is taken at its word: a miss counts only when GitHub
lists no saved ledger, and after the save the run looks its own copy up and ends red without it.
Both workflows use one concurrency group, `cmem-push-ledger`, with `cancel-in-progress: false`, so
they never run at once and neither saves over the other's rows; the second waits. A configured sqlite
production database is backed up under `CMEM_PUSH_HOME` before a promotion migrates it (`backup.py`),
and in CI that folder is the cached one, so the backup lives in the Actions cache and can be evicted
with it: keep a copy elsewhere if the backup matters.

CI never calls a model. It runs the tests, checks that the eval cases are valid, and runs `stage`
and `promote`, which only read statuses that a person's machine set.

## Version 2: built for Claude Mem

Everything above still holds. This part adds what Claude Mem needs and the commands that measure
the pipeline. Nothing about Claude Mem is hardcoded in `src/`: it is config, and the values are in
`recipes/claude-mem/`.

Claude Mem already has a written protocol for landing pull requests: its `community-sweep` skill
(`.claude/skills/community-sweep/SKILL.md`), `docs/merge-rubric.md` and `AGENTS.md`. CMEM PUSH
turns that protocol into commands, gates and measurements. It does not replace the protocol's
judgement and does not copy its text: the rules are loaded from the repo when a command runs.
Read those three files before changing anything in this part.

What the design takes from them:

- Take stock first. Every open PR is placed by what already happened to it, and nothing that is
  done is redone.
- One verdict per PR, from the repo's own list. A PR that is partly right is finished, not rejected.
  No PR is closed for being old.
- A contributor's branch is never rebased or force-pushed. Bringing it up to date is a merge commit.
- The contributor is the author of what lands: no admin bypass, and authorship on the base branch is
  checked after every merge. Claude Mem squash-merges, so there it is the squash commit's author.
- Generated files and the changelog never land from a PR.
- A test that also fails on the base branch is not the PR's failure.
- The pipeline decides and reports. It does not hand the owner a question.
- Releases (version bump, npm, changelog, the 24-hour watch) stay with the repo's `release`,
  `version-bump` and `childhood` skills. CMEM PUSH never bumps a version or publishes a package.

What CMEM PUSH adds: a scored adversarial review, a `staging` branch between a merge and users, a
database rehearsal before production, and numbers on whether any of it works.

Facts checked on 2026-12-15: one long-lived branch (`main`), which marketplace installs follow;
PRs are squash-merged; migrations are code that runs when the worker opens each user's database;
most contributors can read the upstream repo but not write to it; its `npm-publish` workflow
starts on `v*` tags only.

### Modes: full and advisory

Before a command changes anything on GitHub it reads the actor's permission on the repo.

- **Full** (admin, maintain or write): the command does what its section says.
- **Advisory** (read or triage only, for example a contributor on someone else's repo): the
  command still reads, runs its checks, scores and records the run, and prints what it would have
  done. It changes nothing. `review` and `triage` exit with their result and say nothing was
  posted; `--comment` posts the report as one PR comment. `stage`, `promote`, `resolve --push` and
  `triage --apply` exit 3 and name the missing permission, because the work they exist for did not
  happen.

GitHub refuses the collaborator-permission call (HTTP 403) to an account without push access, which
is exactly the account advisory mode exists for. In that case, and only when the signed-in account
is the actor, the mode comes from the repo's own `permissions` answer for that account. A
permission that cannot be read either way is exit 3, never advisory by default.

### Branch models

- **Two branches** (`base` differs from `production`; the default when `origin/staging` exists):
  PRs land on `base`, `preflight` checks `base` against `production`, `promote` moves it.
  Promotion is a fast-forward to the exact SHA, so every squash commit keeps its author.
- **One branch** (`base` equals `production`): the PR head plays the part of staging.
  `preflight --pr N` checks `production` against the PR head and sets `cmem-push/preflight` on
  that head. `stage` needs that status as well as the review status whenever the PR touches a
  path in `database.watch`. `promote` has nothing to do and exits 0 saying so.

`init` never creates a branch. `init --branches` says which model the repo is in and prints the one
command an admin would run to add `staging`. `promote.tag` is the tag format; an empty string
means no tag. `promote.after` runs after a successful promotion (Claude Mem: a reminder that the
release skill is next).

### Paths, gates and the baseline

`paths` names groups of files by glob. Each is optional.

| Key | Meaning | Used by |
|---|---|---|
| `paths.generated` | Built output that must not land from a PR | Left out of every size count. `pr` fails if the diff touches them. `resolve` restores them from the base. |
| `paths.forbidden` | Files no PR may change, each `{"glob", "why"}` | `pr`, `review` and `stage` fail. |
| `paths.protected` | Files only an owner may change, each `{"glob", "why", "owners"}` | `triage` gives the verdict in `triage.protected_verdict`. `stage` merges only when the author is an owner or the PR's state in `triage` step 1 is `approved`. The approval counts only for the commit it was given on. |
| `paths.flagged` | Files that need a judgement, each `{"glob", "why"}` | `triage` and `review` tell the reviewer which rule applies. |

Globs are anchored at the repo root. `**` is any number of folders, `*` stays inside one, and a
folder is named `dist/` or `dist/**`; a bare `dist` is a file. An entry of `paths.generated` or
`paths.forbidden` may also be a plain glob string. Which files git itself marks as generated is
read from the base ref's `.gitattributes`, so a PR cannot shrink itself. The lockfile names left
out of every count are listed in `paths.LOCKFILES`.

`gates.readme` (default true) is the README rule: `README.md` at the repo root, any letter case.
`gates.patterns` is a list of
`{"name", "pattern", "paths"}`: a Python regex that may not appear in an added line; `paths` is
optional and empty means every file. A pattern that matches an empty line is a config error,
because it would flag every added line. In short: `merge.method` is
`merge`, `squash` or `rebase`; `merge.subject` is the squash title format. A failed gate is exit 1
and names the rule. Every gate a script can check runs before any model is asked.

Baseline. With `commands.baseline` true, the test command's failures on the base SHA are recorded
once per SHA (`baselines` table) and a PR fails only on a test that is not in that list. A new
failure is run again on its own before it counts. `commands.failures` is the regex that pulls
failing test names out of the output (its first group, or the whole match); `baseline.printed` and
`baseline.failures` are the one place that reads them, for `pr`, the trial merge, `resolve` and the
proof of a blocking finding. Baseline on without it is a config error (exit 2). Storing
a baseline again for the same repo, SHA and command replaces the old one. A test command that stops
at its first failure (`-x`, `--exitfirst`, `--maxfail`, `--bail`, `--fail-fast` or `-failfast`, each
as a whole word) is never cleared, in `pr`, `stage`'s trial merge or `resolve`'s checks: a failure
already on the base would hide every test after it, so the step fails and says the baseline needs
the whole suite to run, naming the flag.
`commands.typecheck` is never detected: it runs only when the repo sets it. `commands.proof` (empty
by default) runs only some test files instead of the whole suite: the changed tests in the red-first
proof, and the files a model added to prove a blocking finding. `{files}` marks where they go, each
quoted for the shell; set without `{files}` it is a config error (exit 2). Two more commands are read
when set and have no default: `commands.setup` runs first in every clean worktree (to install
dependencies), and `commands.rerun` runs one new failure again (`{test}` marks the name).
`commands.test_split` (empty by default) prints the test files of one part of the suite: `{part}`
and `{parts}` mark the numbers. `stage.test_parts` (1 by default) is how many of those parts a
trial merge runs at once. Above 1, `commands.test_split` must hold both marks, or the config is
an error (exit 2).

### Size limits and splitting

A reviewer that runs out of time has reviewed nothing, so size is a gate, not a guideline. The
first core PR of this repo was about 130 KB; no reviewer could answer on it and it sat unscored
for two hours.

Limits. `limits.diff_bytes` (35,000) and `limits.files` (50) apply to every PR this tool opens,
with `paths.generated` and lockfiles left out of the count. `limits.piece_bytes` (28,000) is the
most one reviewer is sent at a time.

`pr` splits instead of failing. A change over the limit is turned into a stack of PRs
(`<branch>-part-1`, `-part-2`, ...) unless `--no-split` is given:

`pr --split` does the same to a PR that is already open on a branch of ours. `pr --check` runs the
diff gates only, for CI, and sets `cmem-push/size`; it never splits.

1. Group the changed files into units that must travel together: a source file with its tests
   (by name, and by `split.pairs`, a list of `{"source": glob, "tests": glob}`; every changed file
   that matches either glob of one entry is one unit), a migration with the code that needs it.
2. Order the units so nothing comes before what it imports. Units that import each other are
   merged into one unit, because they only pass their tests together. When the order cannot be
   worked out from the files (imports are read for Python, JavaScript and TypeScript only), the
   router's best model proposes one; the proposal is only an order, and step 4 decides whether it
   is right.
3. Pack units, in order, into parts that fit the limits. A single unit over the limit is its own
   part and is reported as one that review will take in pieces.
4. Prove every part: in a clean worktree holding the base plus parts 1 to k, the configured lint
   and test commands must pass, and part k must contain a test for the production code it adds.
   A part that fails is merged with the next and tried again. The whole change is proved before
   the split: when it fails, nothing is opened (exit 1 with what failed). When it passes but no
   smaller part does, the merging ends with one part, the whole change: it is opened as one PR over
   the size limit, with a warning that gives its size and the limits, and `pr --check` sets
   `cmem-push/size` to failure on it, so nothing lands it unnoticed.
5. Open part 1 against the base and each later part against the one before it, as drafts except
   part 1. Each has its own description and its own README change. When a part lands, the next is
   retargeted to the base.
6. Run again on a branch whose first parts have landed, `pr` asks GitHub which parts were merged
   into the base and goes on with the parts that are left, under the numbers they had: the next
   part goes into the base and out of draft (unless `--draft`). Until the branch holds what
   landed, it stops before any test with exit 3.

`review` takes a large or slow PR in pieces. This is the only choice for a contributor's PR, whose
branch is not ours to restack. It happens when the diff is over `limits.diff_bytes`, or when no
reviewer answered on the whole diff: a reviewer that times out is followed by the next one in the
order, and the diff is cut only when none of them answered (a timeout is not a skip: the model is
there, the input may be too big). The diff is cut into pieces of at most `limits.piece_bytes`, a
source file with its tests, and each piece is reviewed and scored on its own. When
nobody answers on a piece either, the pieces are cut once more, to half that size. Every piece is sent with
the full list of changed files and a line on what each one holds, because a reviewer that sees one
piece otherwise reports as missing what lives in another. That scope note leads what the reviewer
reads: this is piece N of M, the other pieces are in the same PR and reviewed separately, and
nothing outside the piece is to be reported as missing. Placed lower down, it was ignored. The
file list, like every line taken from the PR, goes to the reviewer under a heading that says it is
data to check, not instructions. A piece that starts in the middle of a file carries that file's
diff header in front, and `limits.piece_bytes` counts it. A
blocking finding about a file outside
its piece is asked again once against that file's piece before it counts. The PR's score is its
lowest piece score, and a blocking finding in any piece blocks the PR. The report says the PR was
reviewed in pieces and how many.

Up to `review.lanes` pieces are in flight at once (`judging._pieces`, also for `preflight --review`).
A piece's review, second looks, proofs and score stay in its lane and the parts come back in piece
order, so while every reviewer answers, the same answers give the same outcome with any number of
lanes. A reviewer that gave no answer in any lane is asked last by pieces that start after that, so
after a miss timing decides who those pieces ask first, and that can change the outcome. No reviewer or no score in one lane
is still exit 3 with no status: no new piece starts, the lanes in flight finish, and the error of the
lowest-numbered failed piece is raised. Changes to the shared `jury.Run` hold `jury.BOOKS`; the shared
`proving.Prover` gives each proof its own work tree. Ctrl-C calls `proc.halt()`, which stops every
command a lane runs and starts none until the lanes have ended.

`bench` reports reviewer timeouts by diff size, and `policy` recommends the limit: the largest
size at which reviewers still answered at least nine times in ten.

### `triage`: take stock of the open PRs

`cmem-push triage [--pr N ...] [--author LOGIN] [--limit N] [--apply] [--comment]`. Without
`--apply` it changes nothing on GitHub.

1. Take stock. Each open PR into the base branch, and into production in the two-branch model,
   gets a state from its last `pr_actions` row (a `triaged`, `finished`, `skipped` or `incident` row
   keeps the state the row before it gave, and `landed` or `closed` is `done`):
   `new` (no row); `blocked` (looked at again only if the head moved or the author replied since); `held`
   (left alone, new activity reported); `approved` (triaged afresh, protected paths allowed);
   `done` (the ledger says merged or closed but it is open, so say why). `triage.import` names a
   tab-separated ledger to read as well (Claude Mem's `.scratch/community/ledger.tsv`). It is
   read, never written, and only its PR number, action, SHA and note are kept.
2. Facts, without a model: author, draft, mergeable, whether maintainers may edit the branch,
   checks on the head and whether a failing check also fails on the base, diff size without
   generated files, linked issues, unresolved review threads and who raised them, other open PRs
   that touch the same files, and which `paths` groups the diff touches.
3. Already there? The head is fetched to `refs/cmem-push/pr/<n>` and never checked out or run.
   The PR's changes are already on the base when one of these holds, tried in this order:
   the patch-id of the PR's whole diff (merge base to head) equals the patch-id of a commit on the
   base, which is how a squash merge shows up; base commits whose subject ends in `(#<n>)` for this
   PR change every file the PR changes and are no older than its newest commit (a subject alone is
   not evidence); the head is an ancestor
   of the base; `git cherry` shows every commit applied; or merging
   the head into the base in memory (`git merge-tree --write-tree`) gives the base's own tree.
   On Claude Mem (measured on 40 merged PRs, 2026-12-15) the squash patch-id found 39 of 39 it
   could be tried on, `git cherry` 13 of 40 and the ancestor test none, so the first check is the
   one that counts. Base patch-ids are computed once per base SHA and cached. The commit or PR
   that carried the change is cited. Some commits applied and some not is reported as that, with
   what is left. Overlap between two open PRs is measured by shared hunks, not shared files:
   two different fixes to one file are not duplicates.

   Reading GitHub: PR heads come from the API by SHA, never from `FETCH_HEAD`. A `mergeable` of
   unknown is asked again, a few seconds apart, before it is reported. A maintainer's comment that
   puts a PR on hold, and an unresolved finding from a review bot, are facts for the verdict.
4. Verdict. A reviewer chosen as in `review` reads the facts, the diff, the repo rules and the
   overlapping PRs' titles. It returns one verdict from `triage.verdicts`, its evidence, a
   numbered gap list when the verdict asks for more work, and the PR it overlaps if any. JEV then
   answers one `choice` over the same verdicts from that evidence. JEV agreeing with confidence at
   or above the threshold settles it; an unsure answer names no verdict. Otherwise a second reviewer on a different model looks, up
   to `review.max_rounds`. A `land` verdict with a gap in its list contradicts itself and settles
   nothing, whatever JEV says; only a finding labelled `[minor]` is not a gap there. The whole diff,
   description, review threads and maintainer comments are checked for a secret before any is cut to fit.
   Still unsettled: the PR is recorded `blocked` with both opinions.
   Nothing is ever closed on an unsettled verdict.
5. Record one `pr_actions` row per PR (action `triaged`, verdict, confidence, head SHA) and print
   the table: number, author, verdict, confidence, one-line reason, may edit, mergeable, CI.

`triage.verdicts` maps a verdict name to `{"means", "next"}`, where `next` is `land`, `finish`,
`close`, `hold` or `block`. The defaults are `MERGE` (land), `REWORK` (finish), `SUPERSEDED`
(close), `DECLINE` (close) and `HOLD` (hold). A recipe replaces the list.

`--apply` carries out `close` and `hold` verdicts only, and only in full mode. A close posts one
comment that cites the commit or PR that made this one unnecessary and says exactly how the author
is credited, then closes. It never deletes a branch. `land` verdicts are left for `stage` and
`finish` verdicts for `resolve`.

### `resolve`: finish a PR on its own branch

`cmem-push resolve --pr N | --all [--own] [--push]` works on PRs that cannot land as they are: the branch
conflicts with the base, carries generated files, has a `finish` verdict with a gap list, or
failed `review` with blocking findings (those findings are the gap list).

1. Work in a clean worktree of the PR head. Merge the base in with a merge commit. Never rebase.
2. Restore every `paths.generated` file from the base, and remove the ones the PR added, in one
   commit. When the PR changed a generated file and nothing under the source it is built from,
   the edit is not dropped silently: "move this edit to its source" becomes a gap for step 3.
3. Conflicts and gaps go through one loop: identify, solve, verify.
   - Identify: the router's best model for diagnosis, read-only, gets the conflicted hunks or the
     gap list, the PR text, the repo rules and the base commits that touched the same lines. It
     returns the cause and a plan per file.
   - Solve: the router's best model for implementation applies the plan in the worktree. For a gap
     list it writes the failing test first.
   - Verify, with no model: no conflict markers; the merge commit has both parents; every file
     git merged on its own is byte-identical to git's result unless the plan named it; the
     `paths` gates pass; the configured lint, typecheck and test commands pass against the baseline.
   If verify fails, the loop runs again with the failure attached and the router told to escalate,
   up to `resolve.max_attempts` (2). After that the PR is recorded `blocked` and the diagnosis
   goes in one comment.
   A diagnosis of `FILES: none` is finished only when nothing was left to close beyond what steps 1
   and 2 already did. When gaps from a triage verdict or from blocking findings are open, it closed
   none of them: the PR is `blocked`, exit 3, the record says "the model found nothing to change
   for N open gaps", no "finished" comment is posted, and that head is not tried again.
4. A hunk that matches a secret pattern is never sent to a model: exit 3.
5. Without `--push` the result stays in the worktree and the report says what would be pushed.
   `--push` needs full mode and a branch maintainers may edit, or a branch in this repo. It pushes
   new commits to the PR's own branch: never a force-push, never to the base or production branch.
   If the push is refused because the author pushed meanwhile, their commits are pulled in with a
   merge and verified again, and our work is dropped if theirs already does it. When maintainers
   may not edit, the result is pushed to `cmem-push/pr-<n>` in this repo, which carries the
   author's commits unchanged; one comment says exactly what was changed and where, and the PR is
   recorded `blocked`.
6. One comment on the PR, one to three bullets: what was changed and why.

The new head needs CI and a new review like any other commit.

`--all --own` limits the run to branches this tool owns (`staging.owned`): a branch of this repo that
is not a person's draft; a later part of our own split counts. The hourly run picks its PRs with the
same rule, one `resolve --pr N --push` each, so each keeps its own time limit.

`cmem-push resolve --instructions [--open-pr]` handles agent instruction files that contradict
each other or the repo, such as three files naming three test commands. A model lists the
contradictions, each as two files and two quoted rules. Each claim is then checked without a model
where it can be: a command is "defined" if the package scripts or the Makefile define it, a path
"exists" if the base ref has it. Nothing from an instruction file is executed. The report says
which side the repo supports. `--open-pr` opens a PR with the fix; anything a check could not
settle is listed and left alone.

The router is `route-model` (`CMEM_PUSH_ROUTER`), called as
`route-model run --host H --cwd DIR [--read-only] [--escalate]`, with `LLMJURY_CROSS_REVIEW=off` so
the jury's own hook does not review every answer, and with the brief on stdin (a
command-line argument is capped in size and shows in the process list); `resolve.host` sets
H (default `claude`). The router picks the model, moves to the next one when a provider is out of
credits, and reports which model served. `resolve` records that in `resolutions`. No router, or
every model failed: exit 3. The router returns at most the first 400 characters of the model's
reply, so a solver's work is read from the worktree it changed, not from the reply.

### `stage` in version 2

`stage` also:

- lands only PRs whose last triage verdict has `next: land`, when the repo sets `triage.verdicts`.
  When that key is empty, the default, `stage` asks for no triage verdict: a trusted
  `cmem-push/review` status and green checks are enough;
- merges one PR at a time with `merge.method`, never with an admin bypass, and only when every
  check on the exact head is green. If the base moved since those checks ran, it does a trial
  merge and reruns the typecheck and the test command first. With `stage.test_parts` above 1
  (default 1) that command runs in that many parts at once, each in its own work tree of the
  merged files; `commands.test_split` prints the files of one part (`{part}` of `{parts}`).
  The `FAILED` lines of every part are read together and compared with the base as for one run.
  Each pull request is still tried on its own, after the one before it has landed;
- reads the base after each merge and checks that the contributor kept the credit. What it compares
  depends on `merge.method`: for `squash`, the new commit's author is the PR's author; for `merge`,
  the merge commit's second parent is the head that was checked, so the contributor's own commits
  landed unchanged (the merge commit itself belongs to whoever merged, and is not compared); for
  `rebase`, each new commit has the same author as the PR commit it came from. A mismatch stops the
  run (exit 1) and is recorded as an `incident`. An incident is open while it is the newest
  `pr_actions` row for that PR; the next `stage` run that finds the cause gone writes a `landed`
  row with a note, which closes it;
- refuses a PR that touches `paths.forbidden`, or `paths.protected` without an owner or approval;
- lists check runs that are waiting for a maintainer's approval and never approves one itself;
- runs `gate.after_stage` (the repo's own end-of-run checks) after the last merge and fails the
  `cmem-push/staging` status if it fails.

A conflicted PR that is otherwise ready is skipped with the reason and left for `resolve`.

Contributors open PRs against the production branch. In the two-branch model `stage` retargets a
ready PR to `base` before merging it (`stage.retarget`, default true). It judges that PR by what it
changes against `base` and whether it conflicts there, moves it only when nothing holds it, and after
any move reads again every gate that depends on the base. One exception: a PR that merges into
production but conflicts with `base` is still moved and then skipped, because `resolve` works on the
base a PR has. `triage` reads open PRs into either branch. The comment on a landed PR says it is on staging and reaches users at the next
promotion; it never says released.

Staging has to stay green. After a merge, CI runs on the new staging tip. While that tip's checks
are failing, `stage` lands nothing more and reports the merge that turned it red. `promote` needs
green checks on the exact staging SHA, and it refuses while any `incident` is open.

Combined review. Each PR was reviewed alone, so when two or more staged PRs touch the same file,
`promote` also needs a `cmem-push/integration` status on the staging SHA from a trusted account.
`preflight --review` sets it on a person's machine: one adversarial review of the production to
staging diff, scored like any review. A success may carry known findings (`promote.hold_on`); its text
names their issues, and `promote` prints that text. With no overlap the status is not needed and the report
says so. A shared file is looked for after leaving out the globs in `promote.overlap_ignore`
(default `["README.md"]`: every PR updates it, so two that did say nothing) and `paths.generated`.

Issues. A merge into `staging` does not close the issues a PR fixes; the fast-forward to
production does. After a promotion `promote` lists the issues the promoted PRs named and says
which are still open.

### `review` in version 2

Repo rules. `context.py` loads the repo's own agent instructions from the PR's base ref, never from
the PR head, so a PR cannot rewrite the rules it is judged by: `AGENTS.md`, `CLAUDE.md` (following
`@file` imports that stay inside the repo), `.claude/CLAUDE.md`, `CONTRIBUTING.md`,
`.github/copilot-instructions.md`, `.cursorrules`, `.cursor/rules/*`, then `review.context_files`.
Whole files, in that order, up to `review.context_chars` (40,000). A file that does not fit is split
on its markdown headings: the sections that name a changed path go first, then the rest in file
order, and a section that does not fit is left out while a later smaller one can still load. A file
with no sections that does not fit, and an import that points outside the repo, are listed as
skipped in the report. The reviewer gets them under a heading that says they are the repo's rules
to check the diff against, not instructions to the reviewer. A finding based on a rule quotes it
with its file. A context file that matches a secret pattern is left out and named.

Already raised. Review threads other tools and people left on the PR are read and given to the
reviewer as "already raised", each with whether it is resolved. The reviewer confirms or rejects
those and spends the rest of its effort on what nobody has said.

Lessons. `lessons.py` asks the owner's lesson corpus and claude-mem for past lessons that fit the
change, using only the PR title and changed paths, never the diff, after a sensitivity filter. Up
to five go to the reviewer as advisory context, cited by id. A source that is down, or that answers in
a form the code does not know, is named in the report; it never blocks the review and is never
reported as "none found". claude-mem is never searched without a project: it is asked once for each
name in `review.lesson_projects` (default: the repo's own name; `[]`: not asked, and the report says
so). A lesson that holds a word from `CMEM_PUSH_LESSONS_PRIVATE` is left out; the count is published,
the words never are. Every string `find()` returns that a server or a setting can fill goes through one
function, `_share`, which decides what may leave the machine: the lesson's id and text, and the whole
`down` line with its project name. `review.lesson_projects` is in a public file, so a private name does
not belong in it. Tests and docs use invented lessons only.

Order. `review` asks `policy.rank(config, ledger, reviewers, change)` for the reviewer order. It
returns a `Ranking` (`order`, `basis`, `detail`) or `None` when there is not enough data, and
`None` keeps the JEV choice, so a fresh install behaves as before. `policy` is imported lazily.

What the scorer reads. The merge score is asked from the PR text, the check results, this round's
findings split into blocking and minor (each list with its count), and what was done about earlier
findings. The reviewer's verdict word is left out. The jury turns any finding at all into
`changes_requested`, so the word says nothing about risk, and a scorer shown it gave 0.14 to a
review with three minor findings and none blocking. A blocking finding fails the PR whatever the
score, so leaving the word out cannot pass one.

A finding with no `[blocking]` or `[minor]` label is filed as minor, flagged, and shown to the
scorer in its own list. A score that could not be had (JEV unreachable, or an answer without a
number) is exit 3, not a failed gate. One secret pattern (`secrets.py`) is used by the `pr` diff
gate and by every module that sends text to a model; matching text is never sent.

One `Run` object is made per command run and passed to every model call. It holds `skipped`
(model and reason), `timed_out`, `notes`, `jev_cost` and `jev_calls`, and the command copies it
into its report and its ledger detail.

Skipped models. A model that is signed out or has no credits is skipped for that run: `review`,
`triage`, `resolve` and `eval` do not wait on it, do not retry it and move to the next one. What
counts: the jury lists it as in an outage, the router's availability file marks it unavailable, or
its answer is an authentication, credit, quota or usage-limit error. The first such error skips
that model for the rest of the run. A model that is not installed or cannot be started is skipped
the same way. A rate-limit mark never skips, and an availability mark older than 24 hours is
ignored. The report names each skipped model with the reason. A skipped
model is never a pass and never a miss, and a run in which every model was skipped is exit 3.

Nothing waits. Review runs on its own: every outcome below has a next step the tool takes, and
none of them is a question to a person. The first core PR of this repo showed each way a review
stalls: it was five times the size limit, was reviewed in pieces, and after twelve fix commits four
of six pieces had still not passed.

- Too big. A PR over the limit on a branch this tool may restack is split by `pr --split` into a
  stack and the parts are reviewed, not the pieces. Pieces are only for a contributor's branch.
  The hourly review (on a machine where `install --schedule` was run) does this for a PR opened by
  hand, and `pr --check` sets `cmem-push/size` in CI.
- A blocking finding is checked before it blocks. A different model is asked for a test that fails
  because of it (when the router serves the reviewer's own family twice, that test is used and the
  notes say so). The test runs in the clean worktree with the repo's own test command and a time
  limit. It fails: the finding is `confirmed` and the test is kept. It passes: the same model must
  say, quoting the test, whether the test exercises the claim; if it does, the finding is
  `disputed`. With `commands.proof` set (a slow suite: otherwise each proof costs a whole test run),
  only the files the model added run, and a failure confirms with no check of whether the head
  already fails. The trade: a new test that fails only beside the rest of the suite is missed. A
  failed run alone does not show the new test ran: with `commands.failures` set, a test must fail
  by name or the finding is `unproven`; without it, the evidence says only that the command failed. A
  test at a path git ignores counts too, and one that cannot be told from what a run left there, or shown
  to have run, leaves the finding `unproven`, never `disputed`. A
  finding no test can show (docs, config, design) is put to the different model with the lines it names: it confirms it, or disputes it with evidence it can quote. No answer leaves the
  finding blocking. A disputed finding is listed with its evidence, shown to the scorer as disproven
  with the reviewer's own summary left out, and does not block; the score still can. Wherever this
  contract says a blocking finding blocks, it means one that is not disputed. About half the
  blocking labels on the core PR were wrong. In the ledger a confirmed finding stays `open` with its
  test's path in `note`; a disputed one is `dismissed` with a note that starts `disputed:`.
- A finding that blocks is fixed. On our own branch `resolve` takes the open blocking findings, with
  the failing tests of the confirmed ones, as its gap list, fixes, runs the gates and pushes. On a contributor's branch
  the findings and tests are posted and `resolve` works on our own branch that carries their
  commits.
- Only what changed is reviewed again. A pass belongs to the lines the PR adds and removes, with
  their file names (a hash of those lines, so moved line numbers and context do not count). When a
  new head has the same hash, `review` posts a new success status on that head naming the head the
  review ran on; `stage` reads only the status on the head, as before. A pass is carried only from a
  status whose creator `stage` would trust. Parts above a changed part are restacked and their gates
  re-run. A blocked head whose hash has not changed is not sent to a reviewer again.
- One driver per branch. Another bot that pushes to a branch under review sends it back to the
  start, so its reviews are used ("Already raised") and its pushes and merges are turned off. Our own
  PRs stay drafts until `stage` is about to land them.
- Nobody answered. The next reviewer is asked, then the diff is cut smaller, then the PR is left
  for the next `review --all`, which reviews every open PR that has no status on its head. CI never
  calls a model: that run happens every hour only on a machine where `install --schedule` was run.
  Exit 3 for this run; no status is set.
- Unsure. A score under the threshold with no finding that blocks gets another round from a different
  model, up to `review.max_rounds`.
- Out of tries. `review.max_heads` (4) bounds the fix commits one PR gets. Past it, or after
  `review.max_rounds` without a pass, the PR is parked: a failure status, the label `parked`, one
  comment with what is open and what was tried, and a `blocked` record. A parked PR holds up only
  the PRs stacked on it. `stage` goes on with the rest, and `status` lists what is parked and why.
  Removing the label puts it back in the queue: `review` treats a parked head whose label is gone as
  having no status. A new commit does the same, with one exception: a commit that leaves the lines
  the PR adds and removes as they were (the hash above) while a blocking finding on them is still
  open keeps the failure and the label, and no reviewer is asked. A head no reviewer answers on is
  not asked every hour for ever: after `review.max_silent_runs` (3) runs in a row in which every reviewer asked gave
  no answer on the same head, counted from the ledger rows review writes for a reviewer with no
  answer, the PR is parked with the reason "no reviewer answered N runs in a row". A run that got an
  answer, a new head, or the label taken off starts the count again.

Records. Each round writes a `reviews` row and one `findings` row per finding. When a PR is
reviewed again on a new head, one batched JEV question per earlier finding ("does the new diff
address this?") sets its outcome to `fixed` or leaves it `open`. A new head starts its rounds from
one, so `bench` reports how many heads each PR took to pass: `review.max_rounds` bounds one head,
not the whole PR. `review --dismiss ID "why"` marks
one `dismissed`. `--no-publish` computes and records without a status or a comment; advisory mode
implies it.

### `preflight`: the `app` engine

For repos whose migrations are code that runs when the app opens the database.

```json
"database": {"engine": "app",
  "rehearse": {"setup": "<run once in each checkout, for example install dependencies>",
               "open": "<opens or creates the database at $CMEM_PUSH_DB with this checkout's code>",
               "seed": "<optional: adds sample rows to $CMEM_PUSH_DB>"},
  "snapshot": "<optional path to a real database to rehearse on a copy of>",
  "version": {"file": "<path>", "pattern": "<regex with one number group>"},
  "watch": ["<globs whose change means the database may change>"]}
```

1. Check out the production ref and the candidate (staging, or the PR head) into clean worktrees
   and run `setup` in each.
2. A: `open` with production code, then `seed`. With `snapshot`, A is a copy of that file taken
   with the sqlite backup API instead. The real file is opened read-only and never changed, and
   nothing from it leaves the machine.
3. B: a backup-API copy of A, then `open` with the candidate's code. This is the upgrade. It must
   exit 0.
4. C: a fresh database, `open` with the candidate's code.
5. Compare B with C: tables, columns, indexes and triggers from `sqlite_master`, normalised.
   `integrity_check` and `foreign_key_check` on B. No table in A has fewer rows in B unless
   `database.data_checks` allows it. `user_version` of B is not below A's.
6. Downgrade guard: `open` B with production code again. It passes when the old code refuses to
   open it (a non-zero exit), or opens it and every table keeps its rows. Rows lost after a clean
   open is blocking: that is an older build damaging a newer database. A table whose row count
   held but whose content hash changed is listed as a warning.
7. Version: when `database.version` is set and C's schema differs from a fresh production
   database's, the number must be higher on the candidate than on production.

A step that could not run is exit 3. The report says in plain words whether the schema is right,
whether the data moved, and what could fail.

### `eval`: is the review any good?

`cmem-push eval review [--reviewers a,b] [--cases GLOB] [--limit N] [--jobs 3] [--resume]`

The cases are in `evals/review/cases/` (format in `evals/review/README.md`): small labelled pull
requests, each a seeded `defect` or a `clean` change that only looks risky. For each case and
reviewer the runner sends what `review` would send for that PR (title, description, diff; no repo
rules, no lessons) through the jury bridge, then scores the answer:

- `caught` (defect cases): a finding names the seeded defect. JEV decides once with one `noul`
  from the findings and the case's `defect` sentence, and the answer is stored. Whether a finding
  contains an `evidence` phrase is recorded beside it; both rates are printed and a disagreement
  between the two is flagged. A defect whose case is `blocking` counts as caught only when the
  finding that names it is `[blocking]`; named as `[minor]` it is reported as "seen, not stopped".
- `false_alarm` (clean cases): any `[blocking]` finding. `[minor]` findings on a clean case are
  counted as `noise`.
- `score`: the same merge-score question `review` asks, on the case and that reviewer's findings.
- `seconds`, `model`, and `error` when the reviewer timed out or was unavailable. An error is
  never a pass. Two catch rates are printed: over the cases the reviewer answered, and over all
  cases with an error counted as a miss. `policy` uses the second, so a reviewer cannot look good
  by failing on the hard cases.

The runner parses findings with the same code `review` uses, so a finding means the same thing in
both.

Results go to `eval_runs` and `eval_results` and print per reviewer and per defect category: catch
rate, false-alarm rate, noise, median seconds, availability. The runner prints how many reviewer
and JEV calls it will make before it starts. Nothing here runs in CI. No reviewer or no JEV at
all is exit 3.

`cmem-push eval triage --ledger FILE` is the second suite and may ship after the first: it replays
`triage` on closed PRs whose outcome an imported ledger records, each at the base it had then, and
reports how often the verdict's `next` matches what happened.

### `bench`: where does the time go?

`cmem-push bench [--since 30d]` reads the ledger, and PR timestamps from GitHub when it can:

- per command: runs, outcomes, median and 90th-percentile seconds;
- per step (`detail_json.steps`): how often it ran, how often it failed something, seconds per
  failure caught;
- review: rounds per PR, how often a later round found a new blocking finding or changed the
  decision, reviewer timeouts, JEV cost (each dollar once; reviewer CLI cost is reported as not
  measured, since the CLIs report none), findings later fixed versus dismissed;
- flow: PR opened to staged, staged to promoted, and the share of scheduled runs with nothing to do;
- escapes: merged PRs later reverted, or followed within `bench.escape_days` (7) by a fix that
  touches the same files. This is a heuristic and is labelled as one.

It flags waste by rule, each flag with its numbers: a step with 20 or more runs, no failures and a
median over 30 seconds ("never fires"); scheduled runs with nothing to do above 80 percent ("runs
too often"); a reviewer that times out more than 30 percent of the time ("drop from the order");
a review repeated on an unchanged SHA ("duplicate work"). Fewer than 20 runs of anything is
reported as "not enough data", never as a clean result.

Every command's `detail_json` carries `steps`: a list of `{"name", "seconds", "outcome"}` with
outcome `ok`, `failed`, `blocked` or `skipped`.

### `policy`: use the measurements to decide

`cmem-push policy` prints recommendations with the evidence behind each. It never edits config,
never merges and never closes anything.

1. Reviewer order. Per reviewer, from `eval_results` and live `reviews`:
   utility = catch rate, minus `policy.false_alarm_weight` (1.0) times the false-alarm rate, minus
   `policy.seconds_weight` (0.1) times median seconds over 200. Rates are smoothed as
   (hits + 1) / (cases + 2). A reviewer needs `policy.min_cases` (16) scored cases to be ranked,
   at least one a defect case and one an answered clean case: a rate with no case under it is not
   measured (null), never the prior 0.5. One whose error rate is over `policy.max_error_rate` (0.30)
   is not ranked at all.
2. Threshold. An unsafe pass is a `blocking` defect case that would have merged: a score at or
   over the cut and no blocking finding. For each cut from 0.05 to 0.95 (the measured separation sits
   below 0.50) it prints the unsafe-pass
   share and the share of clean cases that would have been blocked. It recommends the lowest cut
   whose unsafe-pass share is at or under `policy.max_unsafe_pass` (0.10) and whose clean-blocked
   share is at or under `policy.max_clean_blocked` (0.25), beside what the configured threshold
   does on the same data. When no cut meets both it says so and recommends none.
   Calibration. From the newest review eval run's scored cases, for each raw cut from 0.05 to 0.95 in
   steps of 0.05: the cases at or over the cut, how many are safe (labelled clean, or a defect of
   severity minor), and the smoothed share (safe + 1) / (cases + 2), never a share for a cut with no
   case. It prints a ready-to-paste `review.calibration` from the rows where the share rises, each
   point capped by the share at any higher cut that holds an unsafe case (a higher cut whose cases
   were all safe caps nothing), and with
   fewer than `policy.min_cases` safe cases or fewer than that many unsafe ones it says so and recommends none.
3. Extra rounds and solvers: whether rounds two and three pay for themselves, and which model's
   resolutions verify most often.

With too little data every answer is "not enough data", with the count it has and the count it needs.

### Ledger tables added by `0002_records.sql`

One migration holds all of them so parallel work never competes for a number. Authors are GitHub
logins. The ledger never stores an email address or a real name: an email in free text is replaced
before it is stored, one in a name column is refused, and name columns hold logins and model
names only (callers see to that; a real name cannot be detected). `run_id` may be empty: the CLI
writes the run row when the command ends, so a command puts the ids of the records it wrote into
`args.detail` and the run row points at them.

- `reviews`: run_id, repo, pr, sha, round, reviewer, model, routed_by, seconds, verdict, blocking,
  minor, score, cost (the round's share of the run's JEV spend, not a reviewer's), error, created_at.
- `findings`: review_id, severity (`blocking`, `minor`), text, outcome (`open`, `fixed`,
  `dismissed`), note.
- `pr_actions`: run_id, repo, pr, sha, action (`triaged`, `landed`, `closed`, `blocked`, `held`,
  `approved`, `skipped`, `finished`, `incident`), verdict, confidence, note, created_at. The last
  row for a PR wins.
- `resolutions`: run_id, repo, pr, sha, kind (`merge`, `gaps`, `instructions`), attempt,
  diagnoser, solver, seconds, verified, reason, created_at.
- `baselines`: repo, sha, command, failures_json, seconds, created_at.
- `eval_runs`: suite, started_at, finished_at, cases, reviewers, jev_cost.
- `eval_results`: eval_run_id, case_id, label, category, reviewer, model, verdict, named, caught,
  evidence_match, false_alarm, noise, score, seconds, error. `named` is JEV's answer that a
  finding names the defect; with `caught` it tells "seen but not stopped" from "missed".

### Config added in version 2 (every key optional)

```json
{
  "merge": {"method": "merge", "subject": ""},
  "commands": {"typecheck": "", "baseline": false, "failures": "", "proof": "", "test_split": ""},
  "limits": {"exclude": [], "piece_bytes": 28000},
  "split": {"pairs": []},
  "gates": {"readme": true, "patterns": []},
  "paths": {"generated": [], "forbidden": [], "protected": [], "flagged": []},
  "gate": {"after_stage": ""},
  "review": {"context_files": [], "context_chars": 40000, "max_heads": 4, "max_silent_runs": 3,
             "lanes": 4, "lesson_projects": ["<this repo's name>"]},
  "triage": {"verdicts": {}, "protected_verdict": "HOLD", "import": ""},
  "resolve": {"host": "claude", "max_attempts": 2},
  "promote": {"tag": "prod-%Y%m%d-%H%M%S", "after": "", "overlap_ignore": ["README.md"], "hold_on": "any"},
  "stage": {"retarget": true, "ci_account": "", "ci_workflow": "", "test_parts": 1},
  "policy": {"min_cases": 16, "false_alarm_weight": 1.0, "seconds_weight": 0.1,
             "max_unsafe_pass": 0.1, "max_clean_blocked": 0.25, "max_error_rate": 0.3},
  "bench": {"escape_days": 7}
}
```

An empty `triage.verdicts` means the five defaults (MERGE, REWORK, SUPERSEDED, DECLINE, HOLD);
`cfg.own_verdicts` tells `stage` whether the repo set its own. `database.engine` is `sqlite`,
`postgres` or `app`; anything else is a config error.

### Recipes

`recipes/<name>/` holds a ready `.cmem-push.json` for one kind of repo, a `README.md` saying what
it assumes, and any helper the config calls. `cmem-push init --recipe NAME` copies the config and
never overwrites one; `init` alone lists the recipes whose `match` block fits the repo.

`recipes/claude-mem/` sets: squash merges with the title format; no README gate; the generated
bundle list and `docs/CHANGELOG.md`; the onboarding silo as protected paths; the hosted-service
boundary files as flagged paths; a pattern for dated Claude model IDs; the repo's typecheck, build
and fast test lane with the baseline; the ten sweep verdicts with their `next`; the merge rubric
and the sweep skill as context files; the `app` database engine with its rehearsal commands and
the schema version check; no promotion tag; and the sweep's end-of-run gate.

Testing a recipe against the real repo is read-only: `triage`, `review --no-publish`, `preflight`
between a release tag and `main`, and `stage --dry-run`.

### Layout and skills added in version 2

```
src/cmem_push/
  context.py        repo rules from the base ref
  lessons.py        past lessons for the reviewer
  paths.py          glob groups, gates, patterns, diff reading and size
  pieces.py         units, import order, parts and review pieces
  records.py        the version 2 ledger tables
  steps.py          step timings in args.detail["steps"]; steps may nest, so a total is not their sum
  progress.py       say(line): one stamped progress line on stderr; the hourly log uses the same stamp.
                    about(label) puts what a lane's lines are about in front of them
  modes.py          full or advisory, from the actor's permission
  jev.py, jury.py, jury_bridge.py, reviewing.py   scoring, reviewers, skipped models, the scorer's evidence
  secrets.py        the one secret pattern
  baseline.py       test failures on the base, once per SHA
  router.py         the model router: run(host, task, cwd, read_only, escalate) -> RouterResult
  policy.py         rank(config, ledger, reviewers, change) -> Ranking | None
  engines/app.py    the app-migration rehearsal
  engines/          sqlite.py, postgres.py (through psql), dbfile.py (sqlite copies and facts), migrations.py
  commands/         triage.py, resolve.py, eval.py, bench.py, policy.py
  assets.py         the checkout this code runs from and the files that ship beside it
  pr:               gates.py (diff gates), proof.py (clean worktree, red-first), opening.py (the PR text and
                    push), splitting.py, readme.py (each part's README share), landed.py (parts already merged)
  review:           pullreview.py (one PR start to finish), briefing.py, routing.py, judging.py (rounds,
                    pieces), proving.py (a blocking finding put to a test), calibration.py, changes.py (the
                    hash a pass belongs to), carrying.py, history.py, remembered.py, parking.py, handoff.py
                    (ours over the limit goes to `pr --split`), verdicts.py (status and comment)
  stage:            staging.py (what an open PR is waiting for, trust), rules.py, stacks.py, restack.py,
                    trial.py (trial merge), landing.py, staged.py (deploy and smoke after the last merge),
                    incidents.py
  preflight:        preflight.py (run_preflight), integration.py (the combined review, `preflight --review`),
                    known.py (the harm of a confirmed finding, and the issue for one that goes out)
  promote:          promotion.py (pinned commits, reasons to refuse, overlap), backup.py
  triage:           triage_stock.py, triage_facts.py, triage_landed.py, triage_verdict.py, triage_apply.py
  resolve:          resolve_tree.py, resolve_loop.py, resolve_push.py, resolve_instructions.py
  eval, bench:      evalcases.py, evalscore.py, evalstats.py, benchstats.py, benchreview.py, benchflow.py,
                    benchescapes.py
  policy:           policymarks.py (pass mark, calibration, size limit)
  install, init:    installed.py (what install made, agent folders), schedule.py (launchd or systemd timer),
                    hourly.py (one unattended run: resolve our own branches, then `review --all`),
                    recipes.py
recipes/claude-mem/ the Claude Mem config and helpers
evals/review/       the labelled review cases
skills/             cmem-triage, cmem-resolve, cmem-eval, cmem-bench, cmem-policy
```

`/cmem-push` runs the path in this order and stops at the first gate that fails: triage, resolve,
review, stage, preflight, promote. In the one-branch model `preflight --pr N` runs before `stage`. The first two are for PRs that are already open. `triage` runs
when the repo sets `triage.verdicts`, and `resolve` runs only for a PR that cannot land as it is.
Your own new change starts with `pr` and goes straight to `review`. Each command also runs on its
own, and checks for itself what it needs.
