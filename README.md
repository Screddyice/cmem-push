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

## JEV decisions

`src/cmem_push/jev.py` is how a command asks JEV a bounded question, such as which reviewer fits a
change or whether a pull request is safe to merge. It starts the launcher named by `CMEM_PUSH_JEV`
(default `~/.local/bin/jev-mcp`), sends one request over stdio and reads the answer.

```python
from cmem_push import jev

questions = {"safe": {"type": "noul", "criteria": {"true": "...", "false": "..."},
                      "instructions": "Is this pull request safe to merge into staging?"}}
result = jev.decide(evidence, questions)  # one to ten questions, each under its own id
score = jev.probability(result["answers"]["safe"]) if result else None
```

- `decide` returns `{"answers", "cost", "clipped"}`, or `None` when JEV could not answer. `None` is
  never a pass. `must_decide` makes the same call and raises `JevError` (exit 3) with the reason.
  A refused handshake, or an empty answer to a question, counts as no answer.
- `cost` is in dollars. It is `None` when JEV reported no usable number, so an unknown cost is
  never counted as a free call.
- `settled(answer)` gives the label of a `choice` answer, or `None` when JEV is unsure: confidence
  under 0.80, the top two probabilities closer than 0.20, or the label `needs_review`.
- Each request is sent once. A request that timed out may have been billed, so it is not sent again.
- Text is cut to 29,000 characters, context to 20,000 and the whole request to 60,000 bytes.
  `clipped` says when something was cut.
- A request that matches the secret pattern (`src/cmem_push/secrets.py`, the one pattern every
  module that sends text to a model checks) is refused before anything is sent.

Tests use `tests/fakes/jev`, a stand-in launcher, through the `fake_jev` fixture in
`tests/fakes/model_fakes.py`.

## Jury bridge

Reviews come from the LLM Jury module, which needs its own Python. `src/cmem_push/jury_bridge.py` is
the one file that touches it. It runs as a script under the jury's Python, reads one request on
stdin and prints one JSON answer:

```sh
echo '{"op": "reviewers", "author": "claude"}' |
  "$CMEM_PUSH_JURY_PYTHON" src/cmem_push/jury_bridge.py "$CMEM_PUSH_JURY_MODULE"
```

- `{"op": "reviewers", "author"}` lists the jury's order for that author, its current outages and
  each reviewer's model.
- `{"op": "ask", "peer", "author", "instructions", "content"}` asks one reviewer. The answer is the
  review, or `ok: false` with the kind and the reason: `outage` (not asked), `no_answer` or
  `bad_answer`.
- It uses four functions from the jury: `ask_peer`, `chain`, `model_for` and `outages`. If one is
  missing it exits 3 before it asks anything, so a jury update cannot turn into a wrong answer.
- One process asks one reviewer. Whatever the jury or a reviewer's CLI prints goes to stderr.
- Exit codes: 0 the bridge worked, 2 a bad request, 3 for either request when the jury could not
  be loaded or lacks one of the four functions, and for `reviewers` when the jury failed while
  listing. A fault inside the jury while one reviewer is asked is `no_answer` from that reviewer
  (exit 0), and nobody is asked when the outage list cannot be read. Every exit prints one JSON line.
- A review counts only in the known shape: `approve` with no findings, or `changes_requested`
  with findings that each say something. Anything else is `bad_answer`.

Tests use `tests/fakes/jury_module.py`, a stand-in jury, through the `fake_jury` fixture in
`tests/fakes/model_fakes.py`.

## Reviewers

`src/cmem_push/jury.py` is what a command calls to get a review. It never imports the jury. It runs
the bridge above under `CMEM_PUSH_JURY_PYTHON`, one process per reviewer, and stops the process
after 200 seconds.

```python
from cmem_push import jury

run = jury.Run()                              # one per command run
for peer in jury.reviewers("claude", run):    # "claude" wrote the change
    result = jury.ask(peer, instructions, content, "claude", run)
    if isinstance(result, jury.Answer):
        break
```

- `reviewers(author, run)` gives the jury's order without the author and without any reviewer on the
  author's model family. An author whose family is not known (a harness such as `cursor`) only has
  itself left out, and `run.notes` says so. Both calls need the run, so every skip and timeout is
  recorded where the report reads it.
- `ask` returns an `Answer` (`peer`, `model`, `verdict`, `summary`, `findings`, `seconds`) or a
  `Failure` whose `kind` says what to do next.
- `skipped`: the reviewer is signed out, out of credits, over a quota or usage limit, in a jury
  outage, or not installed. `ask` records it in `run.skipped` and never asks that reviewer again in
  the run; it answers with the recorded skip instead.
  `reviewers` also skips a reviewer before it is asked when the router's availability file
  (`CMEM_PUSH_AVAILABILITY`, default `~/.local/state/model-routing/availability.json`) marked every
  one of its models unavailable in the last 24 hours. That file is keyed by the provider CLI's
  name, which is the reviewer's name in the jury. An entry that cannot be read skips nobody and is
  noted in `run.notes`; the other entries still count.
- The skip rule reads the failure text. A status code (401, 402, 403) counts beside an error word or
  its HTTP name and `billing` beside its problem, so a number or that word in a tool's own output
  does not take a healthy reviewer out.
- `timed_out`: the reviewer is there, but the input was too big for the time allowed. It is not a
  skip, also when the same message names a limit or an error code. `ask` adds it to `run.timed_out`.
- `failed`: anything else. Try the next reviewer.
- No failure is a pass. A jury that cannot run, or that lost one of the four functions the bridge
  uses, raises `JuryError` (exit 3).
- Text that matches the secret pattern (`secrets.py`) is never sent to a reviewer.
- `run.count_jev(cost)` counts one JEV call on the run. A call whose cost JEV did not report adds a
  note to `run.notes` and nothing to `run.jev_cost`, so an unknown cost is never shown as free.

## Review and merge score

`src/cmem_push/reviewing.py` holds what `review`, `triage`, `resolve` and `eval` share: get one
review, then score it.

```python
from cmem_push import jury, reviewing

run = reviewing.Run()
order = jury.reviewers(author, run)
review = reviewing.ask_review(run, order, reviewing.INSTRUCTIONS, content, author)
score = reviewing.merge_score(run, reviewing.evidence(pr_text, checks, stat, review, earlier))
```

- `ask_review` asks the reviewers in order and returns the first `Review` (`reviewer`, `model`,
  `verdict`, `summary`, `findings`, `seconds`, `tried`). A skipped reviewer goes into `run.skipped`
  and is not asked again in that run. A timeout goes into `run.timed_out`, and that reviewer can be
  asked again with a smaller piece. No answer from anyone raises `ReviewBlocked` (exit 3), which
  carries `tried` and `timed_out`. Its message names every reviewer skipped in the run with the
  reason, also when all of them were skipped before anyone was asked.
- `parse_findings` reads each finding's severity from its `[blocking]` or `[minor]` label. A finding
  with no label is filed as minor and `flagged`.
- `evidence` builds the text the scorer reads. Findings are split by severity and kept whole. The
  reviewer's verdict word is left out, because any finding forces it to `changes_requested`. A
  review that is not an approval and lists no finding is said to be one, so it never reads as clean.
  Measured on 2026-12-15: with the word shown, a review with three minor findings and no blocking
  one scored 0.14. With it left out the same review scored 0.60, blocking findings scored 0.03 to
  0.08 and clean approvals 0.82 to 0.84.
- `merge_score` asks JEV one yes/no question and returns the probability that the change is safe to
  merge. It adds the cost to `run.jev_cost`. A JEV that cannot be reached, or that answers without
  a number from 0 to 1, raises (exit 3): no score is blocked, not a failed gate.
- Evidence longer than JEV reads is refused, not cut, because a cut could hide a finding. The limit
  that counts is the request as sent, in bytes, so text in a script that takes several bytes a
  character is refused sooner.

## Model router

`src/cmem_push/router.py` hands one task to the model router and reports which model did it.
`resolve` uses it to diagnose and fix a conflict or a failing gate.

```python
from cmem_push import router

result = router.run("claude", brief, worktree, read_only=True)
result.ok, result.model, result.output, result.attempts, result.reason
```

- The router is the binary named by `CMEM_PUSH_ROUTER`. Without that it is `route-model` on the
  PATH, then `~/.local/bin/route-model`. No router raises `RouterError` (exit 3).
- It is called once as `route-model run --host H --cwd DIR [--read-only] [--escalate]`, with the
  task on stdin. The router picks the model and moves to the next one when a provider is out.
- `ok` is true when a model served the task, and `model` names it. When every model failed, `ok`
  is false and `reason` lists each one with why. The caller treats that as blocked.
- `output` is the start of the model's reply. The router keeps only the first 400 characters, so
  ask the model to write anything longer into a file in the folder.
- A router that runs past `timeout` (one hour by default), prints no result, or prints one that
  does not agree with its exit code raises `RouterError`. Nothing is retried here.
- A task that matches a secret pattern is never sent.

Tests use `tests/fakes/router`, a stand-in router, through the `fake_router` fixture.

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
