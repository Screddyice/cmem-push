# CMEM PUSH

Take a change from a branch to production with commands that work in any repo: open the PR with
proof it was built test-first, review it adversarially, land it on staging, check staging against
production, and promote.

Every step is a `cmem-push` subcommand and a user-wide skill, so you can type `/cmem-pr` in Claude
Code or run `cmem-push pr` in a terminal.

Status: being built. Each section below is filled in by the PR that ships it.

## Install

_Not built yet._

## Commands

### pr

_Not built yet._

### review

_Not built yet._

### stage

_Not built yet._

### preflight

_Not built yet._

### promote

_Not built yet._

### install, init, status, doctor

_Not built yet._

## Records

The ledger keeps what each command needs to know the next time it runs. Migration `0002_records.sql`
adds seven tables, and `cmem_push.records` reads and writes them:

| Tables | What they hold | Functions |
|---|---|---|
| `reviews`, `findings` | every review round and what it found | `add_review`, `add_findings`, `set_finding_outcome`, `reviews_for`, `open_findings` |
| `pr_actions` | what was done to each PR; the last row for a PR wins | `add_pr_action`, `last_pr_action`, `pr_actions`, `open_incidents` |
| `resolutions` | every attempt to finish a PR, and whether it verified | `add_resolution`, `resolutions` |
| `baselines` | the tests that already fail on a base commit | `put_baseline`, `get_baseline` |
| `eval_runs`, `eval_results` | reviewer answers on the labelled cases | `start_eval_run`, `add_eval_result`, `finish_eval_run`, `eval_runs`, `eval_results` |

```python
from cmem_push import records

records.add_review("owner/repo", 12, sha, "devin", score=0.4, findings=["[blocking] deletes by name"])
records.add_pr_action("owner/repo", 12, sha, "blocked", note="one blocking finding")
records.open_findings("owner/repo", 12)
records.put_baseline("owner/repo", base_sha, "python3 -m pytest -q", ["tests/test_a.py::test_x"], 31.2)
records.get_baseline("owner/repo", base_sha, "python3 -m pytest -q")["failures"]
```

The tables are created the next time a command opens the ledger. An `add_` or `start_` write returns
the new row's id (`add_findings`: a list of ids). A whole-number column takes only a whole number
and a number column only a finite number. Nothing is rounded or converted: `round=1.5`,
`seconds="fast"`, `run_id=True` and `verified="no"` each raise `LedgerError`.
When a review's findings are stored, with it or later through `add_findings`, its `blocking` and
`minor` totals are their count. A review recorded with totals alone keeps the totals it was given.
A read that fails raises `LedgerError` and never returns an empty list. People are stored as GitHub
logins: an email address is taken out of notes before they are saved and refused in a name column
(reviewer, model, routed_by, verdict, diagnoser, solver) and in every other text column, such as the
repo or an eval case id. A version pin such as `lodash@4.17.21` is not an address and stays as
written. A baseline's command and test names are kept scrubbed too, so compare a fresh failing name
through `records.scrub(name)`.

## Version 2 settings

`.cmem-push.json` takes the settings the version 2 commands read. Every key is optional, and these
are the defaults:

```json
{
  "merge": {"method": "merge", "subject": ""},
  "commands": {"typecheck": "", "baseline": false, "failures": ""},
  "limits": {"exclude": [], "piece_bytes": 28000},
  "split": {"pairs": []},
  "gates": {"readme": true, "patterns": []},
  "paths": {"generated": [], "forbidden": [], "protected": [], "flagged": []},
  "gate": {"after_stage": ""},
  "review": {"context_files": [], "context_chars": 40000, "max_heads": 4},
  "triage": {"verdicts": {}, "protected_verdict": "HOLD", "import": ""},
  "resolve": {"host": "claude", "max_attempts": 2},
  "promote": {"tag": "prod-%Y%m%d-%H%M%S", "after": ""},
  "stage": {"retarget": true},
  "policy": {"min_cases": 16, "false_alarm_weight": 1.0, "seconds_weight": 0.1,
             "max_unsafe_pass": 0.1, "max_clean_blocked": 0.25, "max_error_rate": 0.3},
  "bench": {"escape_days": 7},
  "database": {"rehearse": {"setup": "", "open": "", "seed": ""}, "snapshot": "",
               "version": {"file": "", "pattern": ""}, "watch": []}
}
```

A value that cannot work stops the command with exit code 2 and names the key:

- `merge.method` is `merge`, `squash` or `rebase`. `database.engine` is `sqlite`, `postgres` or `app`,
  and `app` needs `database.rehearse.open`.
- `limits.exclude` and `database.watch` are lists of globs. `paths.forbidden` and `paths.flagged` hold
  `{"glob", "why"}`, `paths.protected` holds `{"glob", "why", "owners"}`, and `split.pairs` holds
  `{"source", "tests"}`. An entry of `paths.generated` or `paths.forbidden` may also be a plain glob
  string, and is kept as written.
- `gates.patterns` holds `{"name", "pattern", "paths"}`. `pattern` is a Python regular expression that
  must not match an empty line. `paths` may be left out, which means every file.
- `commands.baseline` needs `commands.failures`, the regular expression that finds failing test names.
- `triage.verdicts` maps a name to `{"means", "next"}`, with `next` one of `land`, `finish`, `close`,
  `hold` or `block`. Left empty, the five defaults apply: `MERGE`, `REWORK`, `SUPERSEDED`, `DECLINE`
  and `HOLD`. `triage.protected_verdict` must be one of the names.
- `database.version` needs both `file` and `pattern`, and the pattern has one group around the number.
- `promote.tag` must produce a tag name git accepts; `""` means no tag.
- The `policy` shares are between 0 and 1, its weights are 0 or more, and counts are 1 or more.

Only `lint`, `test` and `e2e` are detected from the repo. `typecheck` is used only when set.

## Step timings and modes

Two small helpers for the code behind every command.

`cmem_push.steps` times each step of a command into the `steps` list the ledger keeps with the run:

```python
from cmem_push import steps

with steps.step(args, "lint"):
    run_lint()                              # ok when the block ends cleanly
with steps.step(args, "test") as test:
    if failures:
        test.fail("2 tests failed")         # failed, without raising
steps.skip(args, "e2e", "no e2e command is set")
print(steps.render(args))                   # lint: 1.2s ok ...
```

An error inside the block marks the step and still reaches the caller: `blocked` for an exit code 3
error or a crash, `failed` for any other command error.

`cmem_push.modes` reads what the person running the command may do on the repo, before anything on
GitHub is changed:

```python
from cmem_push import config, modes

if modes.mode(args.slug, config.actor()) == modes.ADVISORY:
    ...                                     # read, check and report; change nothing
modes.require_full(args.slug, config.actor(), "stage")   # exit 3 with the missing permission
```

Admin, maintain and write are `full`; triage, read and none are `advisory`. A permission that cannot
be read is an error (exit 3) and never counts as advisory. GitHub refuses the permission call to
accounts without push access, so for those the answer comes from what the repo says about the
signed-in account, and only when that account is the one running the command.

## Schedules

_Not built yet._

## Configuration

A repo needs no config to start. `cmem-push` reads `.cmem-push.json` from the repo root when it is
there, and every key is optional:

```json
{
  "base": "staging",
  "production": "main",
  "commands": {"lint": "", "test": "", "e2e": ""},
  "limits": {"diff_bytes": 35000, "files": 50},
  "review": {"threshold": 0.8, "max_rounds": 3, "author": "claude", "hosted": true,
             "trusted_reviewers": [], "reviewers": {}},
  "database": {"engine": "sqlite", "migrations": "migrations", "seed": "", "data_checks": [],
               "staging_url_env": "STAGING_DATABASE_URL", "production_url_env": "PRODUCTION_DATABASE_URL"},
  "deploy": {"staging": "", "production": "", "smoke": {"staging": "", "production": ""}}
}
```

What is left out is detected:

- `base` is `staging` when `origin/staging` exists, otherwise the branch `origin/HEAD` points at
  (the repo's default branch), otherwise the production branch (the `production` setting, `main`
  unless you change it). This reads what the last `git fetch` left in
  the checkout and does not ask GitHub. A checkout that never fetched `staging` (a single-branch
  clone, or the default CI checkout) falls through to the default branch, so set `base` in the file
  where that matters.
- `commands` come from the `Makefile` (`lint`, `test` and `e2e` targets), then the `package.json`
  scripts, then `pyproject.toml` (pytest and ruff). A later file is read only when a command is
  still not found. Set a command to `""` to switch it off.

A config file that cannot be read, is not valid JSON, or gives a key the wrong type
(`"threshold": "high"`, `"hosted": "false"`), stops the command with exit code 2 and names the file
and the key. `base` and `production` must be branch names. A value that would switch a gate off is
refused the same way:
`review.threshold` must be above 0 and at most 1, and `review.max_rounds`, `limits.diff_bytes` and
`limits.files` must be 1 or more. `trusted_reviewers` and `data_checks` are lists of names, with no
empty entries. Keys `cmem-push` does not know are kept as they are, except a name a Python
dictionary already uses (`items`, `keys`, `get` and the like), which is refused. A config or build
file that is a link pointing nowhere is an error, not a missing file.

These environment variables change where things live:

| Variable | Default | Purpose |
|---|---|---|
| `CMEM_PUSH_HOME` | `~/.cmem-push` | Ledgers and channel checkouts |
| `CMEM_PUSH_CHANNEL` | `dev` from a checkout, else the installed channel | `dev`, `staging` or `production` |
| `CMEM_PUSH_GH` | `gh` | GitHub CLI binary |
| `CMEM_PUSH_DEVIN` | `devin` on the `PATH` | Devin CLI binary: a path, or a name on the `PATH` |
| `CMEM_PUSH_JEV` | `~/.local/bin/jev-mcp` | JEV launcher |
| `CMEM_PUSH_JURY_MODULE` | `~/.local/lib/llmjury/provider_review_hook.py` | LLM Jury module |
| `CMEM_PUSH_JURY_PYTHON` | the `python` beside the jury's own `llmjury` | Interpreter for the jury module |
| `CMEM_PUSH_ACTOR` | `GITHUB_ACTOR` in CI, else your `gh` login | Who is running the command |

Every command takes `--repo PATH` and `--json`, and exits 0 (done), 1 (a gate failed), 2 (usage or
config error) or 3 (blocked: a tool or check could not run). A `--repo` path that does not exist
is exit 2 for every command, `doctor` included. A run you stop with Ctrl-C exits 3 and is recorded
as blocked. Each run of a command adds a row to the ledger at `$CMEM_PUSH_HOME/<channel>/ledger.db`.
A usage error adds one too, under the command it named or `(usage)` when it named none, and never
with what was typed after it; asking for `--help` adds none.

`cmem-push doctor` lists the tools it found and exits 3 when `git` or `gh` is missing, `gh` is
not signed in, or a command file cannot load. Each tool it asks gets 30 seconds; one that hangs is
reported as a failed call.

`cmem-push status` reads the ledger back: recent runs in this repo, how long PRs took to open (only
`pr` runs that ended ok count), and the last `stage` and `promote`.

The tools `cmem-push` starts (`git`, `gh` and later your own lint, test and deploy commands) run
without a terminal. They cannot stop to ask for a password, so sign in first (`gh auth login`, an
SSH agent or a credential helper). When one runs out of time, it and everything it started is
stopped. A command is done when it exits: a process it leaves running in the background, such as a
server started by a deploy script, is not waited for.

## Development

Python 3.11 or newer, with no runtime dependencies. `pytest` is the only thing to install.

```sh
python3 -m pip install pytest
python3 -m pytest -q                 # everything
python3 -m pytest -q tests/e2e       # only the end-to-end tests
PYTHONPATH=src python3 -m cmem_push doctor
```

When you add behaviour, break the new line on purpose and check that a test fails. A test that
still passes with the line broken proves nothing.

Tests never reach the network or your real tools. `tests/conftest.py` gives every test a temp
`HOME` and `CMEM_PUSH_HOME`, and these fixtures:

- `git_repo`: a throwaway repo with a bare `origin`, `main` and `staging` pushed, and an origin URL
  that reads as `acme/widget`.
- `fake_gh`: a stand-in for `gh` driven by rules. `fake_gh.rule(r"^api user$", {"login": "octo"})`
  answers a call; `times=1` lets a later rule answer the next one; `fake_gh.calls()` lists what
  was run. The rules are data, so `tests/fakes/gh` itself never needs editing.
- `run_cli`: runs the real CLI in a subprocess and returns `(code, stdout, stderr)`.

To add a command, add one file to `src/cmem_push/commands/` with a `register(subparsers)` function.
The CLI finds it, gives it `--repo` and `--json`, and records its run in the ledger.

The ledger schema changes only through a new numbered file in `src/cmem_push/migrations/`. A
migration that already ran is never edited, and one that holds its own `COMMIT` is refused.

Commands reach git and GitHub only through the wrappers in `src/cmem_push/`, and those refuse what a
gate should never do by accident:

- A ref, remote, path or PR reference that starts with `-` is refused. A branch can be named
  `--output=x`, and git or `gh` would read it as an option.
- `gitio.push` only fast-forwards. It refuses a refspec that deletes a branch (`:branch`), forces
  one (`+source:branch`), or whose target is not one branch name. With `lease="branch:sha"` it pushes only if the remote branch is still at
  `sha` and the source contains `sha`. The lease must name the branch being pushed to, because git
  checks a lease on that branch alone.
- `gh.pr_merge` needs the head SHA that was checked and merges only while the PR is still at it.
- Command output comes back byte for byte as UTF-8 text: line ends are not rewritten, so a diff of
  a file with Windows line ends still shows them.
- A `gh` call that prints nothing where JSON was expected is a failed call (exit 3). It is never read
  as "no PRs" or "no statuses". The same goes for JSON in a shape the call does not expect, and for
  opening a PR that prints no URL. One `gh` call gets 120 seconds.
- An owner, repo, commit, login or PR number with a slash, dots or a query in it is refused before
  it reaches a GitHub API path, so a value cannot point a call at another endpoint. Every PR call
  also refuses a repo that is not `owner/name` and a base or head branch that `gh` could read as a
  flag, before `gh` runs.
- `base` and `production` must be branch names as git defines them. A revision or a refspec
  (`HEAD~1`, `a..b`, `main:staging`, `@`) is a config error.
- With `--json` a command prints exactly one object, when it ends, even if it gave no answer of its
  own (then `command`, `ok` and `exit_code`). Asking for `--help` runs nothing, so it prints the
  help and no object. If it fails after giving an
  answer, the object is the failure (`ok: false`, the exit code, the error) with the answer under
  `partial`, so a success never sits beside a failing exit code.
- A command file that cannot be imported, fails while registering, or calls `exit` while loading
  stays in the command list and exits 3 when asked for. The
  other commands still run and print a warning, and `doctor` lists the broken file and exits 3.

CI (`.github/workflows/ci.yml`) runs the tests on Python 3.11 and 3.14, on every pull request and on
pushes to `staging` and `main`.

Reddy Review, the owner's QA bot, stays off in this repo: CMEM PUSH reviews and merges its own pull
requests. `EXCLUDE_REPOS` in the bot's service turns it off, and `.shawns-qa.toml` is the backstop.

The contract for contributors and agents is in [AGENTS.md](AGENTS.md).
