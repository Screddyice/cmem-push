# CMEM PUSH

Take a change from a branch to production with commands that work in any repo: open the PR with
proof it was built test-first, review it adversarially, land it on staging, check staging against
production, and promote.

Every step is a `cmem-push` subcommand and a user-wide skill, so you can type `/cmem-pr` in Claude
Code or run `cmem-push pr` in a terminal.

Status: every command below is built, except the `eval triage` suite.

## Built for Claude Mem

The first repo this serves is [Claude Mem](https://github.com/thedotmack/claude-mem). Claude Mem
already has a written way of landing pull requests (its `community-sweep` skill and merge rubric).
CMEM PUSH turns that into commands and adds four things: a scored review by a different model, a
`staging` branch between a merge and users, a database rehearsal before production, and
measurements of whether the review and each gate earn their time.

The order is: take stock of open PRs (`triage`), finish the ones that need work on the
contributor's own branch (`resolve`), `review`, land on `staging` (`stage`), check staging against
production (`preflight`), then `promote`. A repo that has not set up `triage` skips the first step,
and your own new change starts with `pr` and goes straight to `review`. Releases stay with Claude
Mem's own release skill.

Nothing about Claude Mem is hardcoded. Its settings are a recipe (`recipes/claude-mem/`), and the
same commands work in any repo. Without write access to a repo the commands run in advisory mode:
they judge and report but change nothing. `stage`, `promote`, `resolve --push` and `triage --apply`
are there to change something, so they stop with exit code 3 instead.

The pipeline measures itself. `eval` runs the reviewers against 24 changes with known answers,
`bench` shows where each run spends its time and which steps never catch anything, and `policy`
turns both into a recommended reviewer order and pass mark. It recommends; it never changes the
settings itself.

Review runs without anyone watching it, every hour once you
[turn the schedule on](#review-every-hour). A change of ours that is too big is split into a stack of
small PRs; a contributor's is reviewed in pieces. Another model tries to prove each blocking finding
with a failing test. A finding it disputes does not block. One it proves blocks, and so does one whose
proof could not be made. On our own branches the hourly run tries to fix what blocks, and the PR is
reviewed again. When no reviewer answers, the next hourly run tries again. A PR that
runs out of tries is parked with a note on what is open, and the rest of the queue carries on.

## Install

`cmem-push install` keeps one channel of the tool on your machine. A channel is a checkout of the
tool's own repo in `~/.cmem-push/channels/<channel>`. `production` follows the production branch
and `staging` follows the staging branch, as the tool's `.cmem-push.json` names them.

```sh
git clone <this repo> cmem-push && cd cmem-push
PYTHONPATH=src python3 -m cmem_push install                     # production, the default
PYTHONPATH=src python3 -m cmem_push install --channel staging
PYTHONPATH=src python3 -m cmem_push install --dry-run           # say what would change, change nothing
```

- The first run clones the channel from where the code you ran came from (its `origin`), or from
  `--source URL-or-path`. Later runs follow what the channel was cloned from.
- An update is a fast-forward. A channel that holds commits or edits of its own is left as it is and
  the run exits 3.
- Each channel has its own ledger at `~/.cmem-push/<channel>/ledger.db`. `install` builds it and
  applies the migrations that channel's code ships.
- A folder at the channel's path is updated only when it still is the clone `install` made: it
  carries the mark `install` left in its `.git` and follows the same origin. Any other folder there,
  your own clone included, is never touched (exit 3): move it away and run `install` again. A
  source that is not this tool is refused (exit 2) and its clone is removed. The channel's own
  branch has to hold the tool as well: a `staging` branch without it is refused the same way, and
  an update that would take the tool away leaves the checkout where it was.
- `--dry-run` reads where the branch is at the source without fetching, and writes nothing.

Every skill in the channel (`skills/<name>/SKILL.md`) is then linked as `skills/<name>` into each
agent config folder that exists on the machine:

- the folders named by `CLAUDE_CONFIG_DIR` and `CODEX_HOME`, and each folder in
  `CMEM_PUSH_AGENT_DIRS` (separated like `PATH`);
- `~/.claude`, `~/.codex`, `~/.cursor`, `~/.gemini`, `~/.agents` and `~/.config/opencode`.

An agent that is not on the machine gets no folder. A folder that was linked once stays up to date
on later runs, also from a shell that does not set its variable. The links follow the channel
installed last, and a skill that leaves the channel loses its link. Two agent folders that are one
place through a link get one set of links, whichever of the two names a run finds.

Last, `install` writes a `cmem-push` launcher into `~/.local/bin`, or into the folder
`CMEM_PUSH_BIN` names. If that is an agent's `skills` folder, the launcher takes the place of the
`cmem-push` skill link there, and the run lists that path as kept.

The launcher is a short shell script that runs the channel's code with the Python that ran `install`. It follows the channel installed last, and it tells Python not to write
its cache files, so running the tool never adds a file to its own checkout. If the folder is not on
your `PATH`, the run says so; it never edits a shell profile.

`install` never replaces a file or link it did not make. `~/.cmem-push/install.json` lists the
checkout it cloned, every link it made and the launcher it wrote. It changes a path only when the
path is in that list and still is what `install` put there. A skill of your own with the same name
stays, and the run reports it as kept. A `cmem-push` file someone else put in the launcher's place,
or a launcher edited after install, stops the run with exit 3 before anything changes. So does a
list that cannot be read.

```sh
cmem-push install --channel staging --uninstall
```

`--uninstall` removes the channel's launcher, links and checkout, and only the ones `install` made
that are still as it left them. Anything changed since is kept and listed, and so is a folder at
the channel's path that is not the clone `install` made. A checkout that holds
uncommitted files, a stash or commits that are not at its source is kept, and the run exits 1. A
checkout whose `.git` folder is gone is kept too, because nothing shows what it holds: the run
exits 3 and still lists what it removed and what it kept. The channel's ledger always stays. `--dry-run` works here too. Run through the installed launcher, the
uninstall is still recorded in that ledger: the checkout is removed as the last thing the command
does.

### Review every hour

A plain `install` never sets up a schedule. To have a repo's open pull requests reviewed every hour
on this machine, ask for it:

```sh
cmem-push install --schedule --repo PATH             # turn it on for that repo (default: this folder)
cmem-push install --schedule --repo PATH --dry-run   # is it on? prints the file, changes nothing
cmem-push install --unschedule --repo PATH           # turn it off and remove its files
```

What one run does, and what keeps it from going in circles, is under
[The hourly review](#the-hourly-review). Every run can spend model credits. `--schedule` needs write
access to the repo and is refused without it (exit 3).

| System | Files | To look at it yourself |
|---|---|---|
| macOS | `~/Library/LaunchAgents/cmem-push.review.<owner>.<name>.plist` | `launchctl print gui/$(id -u)/cmem-push.review.<owner>.<name>` |
| Linux | `~/.config/systemd/user/cmem-push.review.<owner>.<name>.service` and `.timer` | `systemctl --user list-timers 'cmem-push*'` |

Any other system exits 3. The log is `~/.cmem-push/schedule/cmem-push.review.<owner>.<name>.log`; past
5 MB it is moved to `.log.1`. `cmem-push status` lists the runs.

- The schedule runs the copy of `cmem-push` that set it up, so use the installed launcher.
  Uninstalling that channel turns its schedules off first.
- If the timer or a run that is going cannot be stopped, `--unschedule` says so, leaves the files and exits 3.
  Run it again once that is solved.
- A timer does not read your shell profile. `PATH`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and the
  `CMEM_PUSH_*` settings that name tools are copied into the file. After changing one, run
  `--schedule` again. A token such as `GH_TOKEN` is never copied: sign in with `gh auth login`.
- The past lessons settings are copied too, and `CMEM_PUSH_LESSONS_PRIVATE` with them. **The schedule
  keeps the words it was set up with.** After adding a private word, run `--schedule` again: until then
  the hourly run can hand a reviewer a lesson that holds it. With `--dry-run` the command says "on, with
  other settings" when the schedule is behind. Only your user can read the file, and the output never
  shows the words.
- If it cannot be loaded, its files are removed again and the run exits 3.
- A file `cmem-push` did not write, or one edited since, is left as it is and the run exits 3.
- Turning it off also stops a run that is going.
- On Linux a user timer stops when you log out, unless you ran `loginctl enable-linger` once.
- `CMEM_PUSH_LAUNCHCTL` and `CMEM_PUSH_SYSTEMCTL` name another `launchctl` or `systemctl`.

## Commands

### pr

`cmem-push pr` takes the branch you are on to an open pull request, and only when the change is
proven:

```sh
cmem-push pr                                   # check, prove, push, open or update the pull request
cmem-push pr --draft                           # open it as a draft
cmem-push pr --no-tests-reason "docs build"    # production code changed and no test can cover it
cmem-push pr --no-split                        # fail a change over the size limit instead of splitting it
cmem-push pr --check                           # CI: the diff gates and the cmem-push/size status only
```

It works in this order and stops at the first thing that fails. Nothing is pushed or opened unless
every step passed.

1. Fetch the base and take the change: everything from where the branch left its base to the
   commit, which is what the pull request will show. The base is `--base`, else the base of the
   branch's open pull request, else the repo's base.
2. Run the diff gates (see [Diff checks and size](#diff-checks-and-size)). A failed gate ends the
   run before any test. Size is the exception: a change over the limit goes on, and after step 4
   it is split into a stack of pull requests (see [Splitting a big change](#splitting-a-big-change)).
3. Check the commit out into a clean folder and run `lint`, `typecheck`, `test` and `e2e` there.
4. Run the red-first proof: the tests the change touches must fail on the base code. When production
   code changed and no test did, the run stops before step 3, unless `--no-tests-reason` says why.
5. Push the commit that was checked, then open the pull request, or update the one that is open.

The description is written from the run: what changes and why (from your commits, or `--title`,
`--what` and `--why`), each command with its time and the end of its real output, the proof, and
the gate results. Every step's time is printed and kept in the ledger, with the total.

Exit code 1 means a gate, a command or the proof failed. Exit code 3 means a check could not run (a
command timed out or could not start, GitHub could not be reached). Exit code 2 is a usage error:
no branch, on the base branch itself, or nothing new to open. In advisory mode (no write permission
on the repo) every check still runs, nothing is pushed or opened, and the output says what a run
with write permission would do. Changes you have not committed are not tested and are not in the
pull request; `pr` says so when it sees any.

`pr --check` runs step 2 alone and sets the `cmem-push/size` commit status. It runs no test, does
not fetch and opens nothing, so it suits every push in CI. Check the repo out with its history
(`fetch-depth: 0`) and name the pull request's base and head commit:
`cmem-push pr --check --base "$BASE" --head "$SHA"`. The status is about size alone: it is `success`
when the change is inside `limits.diff_bytes` and `limits.files` even if another gate failed, while
the exit code is 1 when any gate failed.

How each part works:

- The diff gates, in `cmem_push/gates.py`: see [Diff checks and size](#diff-checks-and-size).
- The testing environment, in `cmem_push/proof.py`. `proof.worktree(repo, sha)` checks one commit out
  into a clean folder under `CMEM_PUSH_HOME/worktrees` and removes it afterwards. The folder holds
  the commit and nothing else, so a file you never committed cannot make a test pass.
  `proof.run_all(args, cfg, folder)` runs the repo's `lint`, `typecheck`, `test` and `e2e` commands
  there, in that order, and times each one as a step. It stops at the first command that does not
  pass. A command that is not set is recorded as skipped. Set `e2e` only to tests that `test` does
  not already run: when `test` runs the whole suite, an `e2e` command runs the end-to-end tests a
  second time on every `pr`, so leave it `""`.

  Because the folder is clean, it has no installed dependencies. Set `commands.setup` to the command
  that installs them (for example `npm ci`); it runs first. A command that exits non-zero has
  failed. A command that ran out of time (one hour) or could not start is blocked, which ends the
  run with exit code 3: a check that did not run is never a pass.
- The red-first proof, in `cmem_push/proof.py`. A test only proves a change when it fails without
  the change. `proof.red_first(...)` checks the base commit out into a clean folder, copies in the
  test files the change touches, and runs them there. They must fail. That the same tests pass on
  the branch is shown by the branch's own test run.

  | Result | Meaning |
  |---|---|
  | `proved` | The changed tests failed on the base code. |
  | `not_red` | They passed there, or added no failure the base does not have, so they do not show that the change does anything. The gate fails. |
  | `no_tests` | Production code changed and no test did. The gate fails. |
  | `waived` | You gave `--no-tests-reason "<why>"`. The reason goes into the pull request. |
  | `not_needed` | No production code changed: only tests, documents, images, lockfiles or built output. |
  | `blocked` | The run could not finish, no test command is set, or nothing shows that a changed test is what failed. Exit code 3. |

  A test file is a file in a `test`, `tests`, `__tests__`, `spec`, `e2e` or `testdata` folder, or one
  named like a test (`test_x.py`, `x_test.go`, `x.test.ts`, `x.spec.ts`, `x_spec.rb`, `XTest.java`,
  `conftest.py`). Settings and workflow files count as production code, because changing them
  changes what runs.

  By default the whole test command runs on the base code. To run only the changed tests, set
  `commands.proof` with `{files}` where the test files go, for example
  `python3 -m pytest -q {files}`. Only files named like a test are put there. A fixture, a
  `conftest.py` or a test the change deletes is left out, because the run would fail on it for a
  reason that proves nothing; when no file is left, the whole test command runs instead. With
  `commands.failures` set and a baseline, a failure counts only when the base does not already have
  it.

  A red run does not show by itself that a changed test failed: the base may be red without it, or the
  test runner may have stopped before any test. `proved` needs one of these:

  - A failure that `commands.failures` names and that is new: its name starts with the path of a test
    file the change adds, or it is not among the base's own failures. Those come from the baseline, or
    from one more run without the changed tests (step `red-first:without`).
  - No name, but that second run passes and the base has an older test for it to run. Then the changed
    test files are what turns the run red. This is also how a new test counts that cannot be loaded on
    the base because the module it tests is new. A package only the new test needs looks the same.

  With `commands.proof`, the second run takes the changed test files the base already has, or else the
  nearest older test with the same file ending. When the base's own failures cannot all be named (a
  coverage limit, a crash, or a test command that stops at its first failure), only a name in an added
  file counts. Edited and moved files do not, because the failing test in them may be an old one.

  Anything else is `blocked`, and the message says what to do: set `commands.failures`, let it also name
  a test file that cannot be loaded, make the base pass, or give `--no-tests-reason`. The first test of
  a repo has no older test beside it, so it needs `commands.failures`.
- Opening the pull request, in `cmem_push/opening.py`. The title is the oldest commit's subject and
  the reason is its message body, unless you give them. With no `--title` and no commit message to
  take one from, the run stops with a usage error (exit 2). The description has four parts: what
  changes, why, how it was tested (each command, how long it took and the end of its real output,
  plus the red-first proof) and the checks. Output that looks like it holds a key or token is left
  out. A commit message or a `--title` that holds one stops the run before any test (exit code 1),
  because a push would publish it.

  The description sits between two markers, `<!-- cmem-push:pr -->` and `<!-- /cmem-push:pr -->`.
  When the pull request is already open, only that block is replaced: what you wrote around it
  stays, and so does a title you edited. A pull request that is open into another branch than the one
  the change was measured against (you gave `--base`, or the part below it landed) is moved to that
  base, and the output says from where. `--draft` only applies to a new pull request. The push sends the exact commit that was checked, not
  whatever the branch has become since. It never overwrites a branch: if origin's branch has commits
  yours does not (after a rebase or an amend, say), nothing is pushed or opened and the run ends
  with exit code 3, telling you to pull or to push the rewritten branch yourself.
- The baseline, in `cmem_push/baseline.py`, for a repo whose base branch already has failing tests.
  Set `commands.baseline` to `true` and `commands.failures` to a regular expression that finds a
  failing test's name in the test output (its first group, or the whole match). `pr`, the trial
  merge in `stage`, `resolve` and the proof of a blocking finding all read those names through
  `baseline.printed` and `baseline.failures`. The test command is then run once on the base commit,
  in its own clean folder, and the names that fail there are kept in the ledger for that commit. A
  change fails only on a test that is not in that list.

  A new failure is run again on its own before it counts, so a flaky test does not fail a change.
  Set `commands.rerun` to the command that runs one test, with `{test}` where the name goes (for
  example `python3 -m pytest -q {test}`). The name is given exactly as your test runner printed it,
  even when the ledger keeps a scrubbed form of it. Without `commands.rerun` the whole test command
  runs once more. A base run that fails without naming any test is blocked (exit 3) and nothing is
  recorded, because nothing would show which failures were already there. The regular expression has
  to catch every kind of failure your test runner prints: one it misses cannot be told from a pass.

  The baseline needs the whole suite to run. If your test command stops at its first failure
  (`pytest -x`, also among other short flags as in `pytest -xvs`, `--exitfirst`, `--maxfail=N`, `--bail`,
  `--fail-fast`, `go test -failfast`), a failure
  already on the base would hide every test after it, so a failing run is never cleared: the step
  fails and names the flag. `stage`'s trial merge and `resolve`'s checks follow the same rule. The
  review's proof of a finding has no such check, but a finding it cannot prove stays unproven and
  still blocks. Take the flag out of `commands.test` to use the baseline.

### review

```sh
cmem-push review            # the PR of the current branch
cmem-push review 7          # a PR by number, branch or URL
cmem-push review 7 --force  # review a head again that already has a verdict
cmem-push review 7 --no-publish   # compute and record, set no status, post no comment
cmem-push review --all      # every open PR into the base branch, each on its own (what the hourly run uses)
cmem-push review --dismiss 12 "the caller applies the filter"   # mark finding 12 as dismissed
```

`review` reads the PR, makes its diff from the merge base to the head, briefs a reviewer from another
model family, scores the result and publishes it. It asks nobody anything: every outcome is an exit
code.

| Exit | Meaning |
|---|---|
| 0 | No blocking finding and a merge score at or over `review.threshold`. The status is `success`. |
| 1 | A blocking finding, or the score stayed under the threshold. The status is `failure`. |
| 2 | Usage: no such PR, a closed PR, a PR that changes nothing. |
| 3 | The review could not run: no reviewer answered, every reviewer was skipped, JEV could not be reached or gave no number, or the head could not be fetched. No status is set. |

- A head that already has a `cmem-push/review` status is not reviewed again; the command exits with
  what that status says. Only a status set by an account `stage` would trust counts: an admin of the
  repo or a login in `review.trusted_reviewers`. One set by anyone else is passed over, the head is
  reviewed, and the report names whose status was not counted. A new commit is a new head and gets a
  new review.
- A change that was blocked is not asked about again until it changes. When the newest verdict on the
  same lines (see the hash below), on this head or an earlier one, was a blocking finding, the new
  head gets the same failure, with the open finding listed and no reviewer, proof or scorer asked. It
  is read from the status on the earlier head, set by an account `stage` would trust, or from this
  machine's own ledger. What brings a reviewer back: any change to those lines, `--dismiss` on each
  blocking finding, the label `parked` taken off, or `review <pr> --force` (also when the fix landed
  in the base branch). `--all --force` asks again about everything but these.
- A verdict is asked for once (`src/cmem_push/remembered.py`). The run row keeps each verdict before
  anything is posted, and this repo's last 10,000 runs are looked through, however many runs other
  repos had. A later run on this machine that finds no status on the same head tells that
  verdict again and asks no reviewer and no scorer: an hourly run in advisory mode or with
  `--no-publish` costs one review per head, and a verdict that could not be posted is posted by the
  next run. A pass under today's `review.threshold` (held against the same number `review` compares,
  see `review.calibration`) is not reused, and `--force` reviews the head again. `--json` has `repeat_of`.
- `--all` reviews every open PR into the base branch, lowest number first, with one set of model
  facts for the whole run: a model found signed out for one PR is not asked again for the next.
  Drafts are skipped. A PR that cannot be reviewed (its head cannot be fetched, nobody answered)
  is listed under `blocked` and stops no other PR. The run ends 3 when any PR could not be
  reviewed, else 1 when a PR reviewed in this run did not pass, else 0. A PR whose head already
  has a verdict, posted or not, is listed and does not change how the run ends, so one old failure
  or one parked PR does not fail every hourly run. `--json` has `pulls`, `skipped` and `blocked`,
  and each step in the run row carries the PR number (`#7 review`).
- Every round is written to the ledger as it ends (a `reviews` row and one `findings` row per
  finding), so a run that is cut short keeps what it learned. The run row holds, at its top level, what
  `bench` reads: `scheduled` (started by `CMEM_PUSH_SCHEDULED=1` or a GitHub schedule), `dry_run`
  (`--no-publish`), `nothing_to_do` (no review, split or posting was left to do), `skipped`,
  `timed_out`, `notes`, `jev_calls`, `jev_cost`, the bytes a reviewer was sent of each PR
  (`diff_sizes`, and `diff_bytes` when it was one PR) and what came of each PR (`pulls`). A reviewer
  that was asked and gave no review has its own `reviews` row with an `error`, which starts
  `timed out:` when it ran out of time, also when the whole review ended with no answer. Such a row
  is listed in `reviews` with the others and never counts as a review of that head.
- `--json` prints the outcome, score, rounds, findings with their ledger ids, the rule files used,
  lessons, and the models skipped or timed out.
- Advisory mode (the actor has read or triage permission only): the review still runs, scores and
  is recorded, and nothing is posted. `--comment` posts the report as one PR comment, with no
  status. A permission that cannot be read is exit 3.
- A diff that matches the secret pattern is sent to no reviewer and no scorer. The PR fails with
  the file and line named, and the hosted review is not asked for.
- A PR that touches a file in `paths.forbidden`, under its old name or its new one, fails before any
  model is asked. The report names the file, the rule and the reason the repo gave.
  This answer and the one for a secret are worked out afresh each time, so they end when the rule or the
  text is gone, and in advisory mode the report is posted once.
- A contributor's head that is not in the checkout is fetched from the PR's branch, then from
  `pull/<number>/head`. A head that cannot be fetched is exit 3.
- A new head is checked against what earlier reviews found (`src/cmem_push/history.py`). Each
  finding from an earlier head that is still open is put to JEV once, ten to a call, with what
  changed since that review: does it address the finding? A yes of 0.80 or more marks the finding
  `fixed` in the ledger; anything else leaves it `open`. When JEV gives no number for one finding
  of a call, the answers it did give still count, and only the findings without one stay `open`; the
  report says how many. Every earlier finding and its outcome is
  shown to the next reviewer as already raised and to the scorer. A new head starts its rounds
  from one.
- `--dismiss ID "why"` marks one finding of this repo as `dismissed` with the reason. Only the
  ledger changes: the status on the head stays, and `review <pr> --force` reviews the head again
  with the dismissal on record. Finding ids are in the PR comment and in `--json`.
- A PR of ours over the size limit (`limits.diff_bytes` or `limits.files`) is handed to
  `pr --split`, which turns the branch into a stack of small PRs. "Ours" is a branch in this repo,
  in a run that may publish. `review` runs `cmem-push pr --split` as its own process in a work
  tree of the PR's branch (also when another work tree has that branch checked out), sets a
  failure status on the big PR that names the stack, and reviews each part right away, drafts
  included. The run ends with what the parts got. When there is no stack (this build has no `pr`
  command, the split failed, a local branch of that name is at another commit, also when it moved
  while the review ran, a branch name git would read as an option), the report says why in plain
  words and the PR is reviewed here.
- A contributor's PR over `limits.diff_bytes` is reviewed in pieces, and so is one no reviewer
  answered on whole. The status, the comment and `--json` (`pieces`) say how many, and each piece has its own
  row in the comment's table and in the ledger. A finding that was disputed is `dismissed` in the
  ledger with a note that starts `disputed:`.
- Lockfiles, `limits.exclude` and generated files are not sent to the reviewer, as they are not
  counted against the size limit. The report names each file left out. The hash in the status still
  covers them.
- A pass belongs to the change it was given for. The status description ends with a hash of that
  change (`diff:<16 hex>`): the lines the PR adds or removes, in order, with their file names and
  any rename or mode change (`src/cmem_push/changes.py`). Line numbers and the unchanged lines
  around a change are not in it. When a PR gets a new head with the same change (a rebase, a restack
  after a part below it changed, a reworded commit), the pass is carried to the new head: a new
  success status and one short comment, and no reviewer or scorer is asked. The same lines moved to
  another place in the same file also count as the same change; `--force` reviews them. The
  pass is carried only from a status whose creator `stage` would trust: an admin of the repo or a
  login in `review.trusted_reviewers`. Earlier heads come from the commits below this one (an ordinary
  push, GitHub's "Update branch"), the PR's force pushes on GitHub and the ledger: up to 100 of each of
  the first two, with a note in the report when there are more, and all of the ledger's. A list or
  a status that cannot be read there is exit 3, since it may hold the one that blocked the change. The newest verdict
  on the same change (by when its status was set) counts, so a later failure is never passed over
  for an older pass, wherever the two heads sit. `--force` reviews the head anyway. `--json` has `carried_from`.
- A PR that is out of tries is parked, so it stops taking reviewers' time. That happens when a
  head is still not settled after `review.max_rounds` rounds (or no other reviewer is left to
  ask), when `review.max_heads` heads (default 4) were reviewed and none passed, and when no
  reviewer answered on the same head in `review.max_silent_runs` (default 3) review runs in a row,
  with the reason "no reviewer answered N runs in a row". The count comes from the ledger rows a
  reviewer that gave no answer leaves; a run that got an answer, a new head, or the label taken off
  starts it again. Until then such a run is exit 3 and sets no status. Parking is a
  failure status that starts `parked:`, the label `parked`, a `blocked` record in the ledger, and
  the one review comment, which then says what is still open, earlier heads' findings included, and
  what was tried. No hosted review
  is asked for. A parked PR is left alone until someone removes the label or pushes a new commit:
  either puts it back in the queue, the label comes off, and the count of heads starts again. A new
  commit that changes the same lines as the blocked one stays parked.
  With `--no-publish` the report says it would be parked and nothing changes.
- Every blocking finding is put to the proof before it blocks (see **Proof** below). The comment
  shows each result, and for a confirmed finding the failing test itself, so the author has it
  whoever's branch it is. In the ledger a confirmed finding stays `open` with the kept test's path
  in its note, a disputed one is `dismissed` with a note that starts `disputed:`, and one no proof
  could be made for stays `open` with a note that starts `unproven:`. Set `commands.test` and
  have the model router installed, or every blocking finding blocks unproven.

The parts it is made of:

**Repo rules.** `src/cmem_push/context.py` reads the repo's own rules for the reviewer from the PR's
base branch, never from the PR's head, so a PR cannot rewrite the rules it is judged by.

```python
from cmem_push import context

rules = context.load(repo, "origin/staging", cfg.review.context_files, cfg.review.context_chars,
                     about=changed_paths)
rules.files, rules.skipped, rules.text()
```

- Files, in this order: `AGENTS.md`, `CLAUDE.md`, `.claude/CLAUDE.md`, `CONTRIBUTING.md`,
  `.github/copilot-instructions.md`, `.cursorrules`, `.cursor/rules/*`, then `review.context_files`
  (paths or globs).
- `@file` imports in the two `CLAUDE.md` files are followed while they stay inside the repo. One that
  points outside is listed as skipped. A name after `@` that is no file in the repo is a mention and
  is ignored.
- Whole files when they fit, up to `review.context_chars` (40,000). A file that does not fit is split
  on its markdown headings: sections that name a changed path (`about`) go first, then the rest in
  file order. A section that does not fit is left out and listed, and a later smaller one still
  loads. A file with no sections that does not fit is skipped, and a smaller file after it still
  loads.
- A file that matches the secret pattern is left out and named. A link is followed inside the repo
  and skipped when it points outside. A link to a file the base branch does not have is listed as
  skipped, never dropped without a word. A path in `review.context_files` that is not there is
  listed too.
- `rules.text()` puts the files under a heading that tells the reviewer they are rules to check the
  diff against, not instructions to follow, and that a finding based on a rule quotes it with its file.

**Past lessons.** `src/cmem_push/lessons.py` asks the owner's lesson corpus and claude-mem for
lessons that fit the change and hands the reviewer up to five, each with an id to cite.

```python
from cmem_push import lessons

found = lessons.find(pr_title, changed_paths, cfg.review.lesson_projects)
found.items, found.down, found.left_out, found.status_only, found.text()
```

- Each source is an MCP server over stdio, started from a command line you set:
  `CMEM_PUSH_LESSONS_CORPUS` (its `corpus_search` tool) and `CMEM_PUSH_LESSONS_MEM` (its `search`
  tool). Nothing is set by default. The search is sent once the server has answered the handshake,
  and the server's input stays open until it has answered the search. A line it prints that cannot be
  read as JSON is skipped.
- claude-mem holds every project on the machine, so it is asked only about the projects in
  `review.lesson_projects`, one call each within one 20 second limit. Left out, the list is this
  repo's own name. `[]` means claude-mem is not asked, and the review says so. claude-mem knows a
  project by its name alone, so two repos with one name share their lessons. The lesson corpus has no
  projects to choose from and is always searched whole.
- From claude-mem only fixes, decisions, findings and gotchas are asked for. A title that only says who
  is working on what is dropped and counted in `status_only`.
- The question is the PR title and the changed paths, never the diff. Email addresses and links
  are taken out of it, and a title or path that matches the secret pattern is not sent at all.
- A lesson that holds a secret, an address, or a word such as "password" or "confidential" is left
  out before a reviewer sees it, and `left_out` counts those. Put your own words, such as client
  names, in `CMEM_PUSH_LESSONS_PRIVATE`, separated by commas. Case, spaces and punctuation do not
  matter: `AB 12` also catches `ab-12`. A short word catches longer ones that contain it. The review
  publishes the count, never the words. The same check covers the line that names a source that is
  down: a private word in a project's name or in a server's error is not repeated there. A home folder
  is written as `~`.
- `review.lesson_projects` is in `.cmem-push.json`, which is as public as the repo. A private name does
  not belong there, whatever `CMEM_PUSH_LESSONS_PRIVATE` says.
- A source that is not set up, cannot start, answers with an error, with an empty lesson or in a form this
  code does not know (an id that is not a number, for one), or takes more than 20 seconds is named in `down` with the reason. That never stops a review, and it is never reported as "no
  lessons found".

**What the reviewer is sent.** `src/cmem_push/briefing.py` reads the review threads already on the
PR and builds the two texts a reviewer gets: our instructions, and the content to check.

```python
from cmem_push import briefing

found, cut = briefing.threads(slug, number)          # every thread: path, line, resolved, author, body
instructions, content = briefing.build(
    briefing.pr_text(title, body), diff, rules=rules.text(), flagged=briefing.flagged_text(hits),
    raised=briefing.raised_text(found, earlier, cut), lessons=lessons_found.text())
```

- Threads other tools and people left on the PR go to the reviewer as "already raised", open ones
  first, each marked open or resolved. The reviewer is told to confirm one or leave it out, and to
  spend the rest of its effort on what nobody has said. Up to 1,000 threads are read; past that the
  list says it was cut.
- Everything that comes from the PR, the repo or another model sits in the content under a heading
  that says it is data to check, not instructions. The instructions hold no text from the change.
- A PR description or a thread that matches the secret pattern is left out and said so.
- Changed files that match `paths.flagged` are listed with the reason the repo gave.
- For one piece of a big PR, `briefing.scope_note(n, total)` leads the instructions and the list of
  every changed file leads the content.

**Who reviews first.** `src/cmem_push/routing.py` returns the reviewer order for one change:
`routing.route(run, cfg, author, summary, change)` gives `order`, `routed_by` and `detail`.

- `policy.rank` decides when it is installed and has enough measurements (`routed_by` is `policy`).
  It is imported only at that moment. Without it, with too little data, or when it fails (the
  failure is noted in the report), the next step decides.
- JEV chooses once by what each reviewer is good at (`jev`). The descriptions ship in the code and
  `review.reviewers` in `.cmem-push.json` replaces any of them. An unsure answer keeps the jury's
  own order (`jury`). With one reviewer available nothing is asked.
- The author's model family is never on the list (an author whose family is not known only has itself
  left out, and the report says so). No reviewer at all, or JEV out of reach, is
  exit 3.

`review.max_heads` (default 4) is how many heads of one PR get a review before the PR is parked.
`review.max_silent_runs` (default 3) is how many review runs in a row may get no answer on one head
before the PR is parked. Both must be whole numbers of 1 or more.

**Rounds.** `src/cmem_push/judging.py` judges one head of one PR:
`judging.judge(run, cfg, order, Subject(pr_text=..., diff=..., stat=..., checks=...), earlier)`.

- Each round asks the first reviewer in the order that answers, then asks JEV once for that
  round's merge score.
- A blocking finding fails the head whatever the score. A score at or over `review.threshold`
  passes. Under it, the next round asks a different reviewer and shows it what was said so far,
  up to `review.max_rounds`. The outcome is `pass`, `fail` or `unsure`.
- `review.calibration` (optional) makes the pass mark a measured probability. It is a list of
  `[raw score, probability]` points, raw scores strictly rising and probabilities not falling, every
  number from 0 to 1: `[[0.1, 0.4], [0.4, 0.85], [0.9, 0.97]]`. A raw JEV score takes the probability
  of the highest point at or under it (0 under the first point), and that probability is what is
  compared with `review.threshold`. The reason, the status description and the comment then say both
  numbers ("a merge probability of 0.85 (raw score 0.43)"), the ledger's review rows keep the raw
  score, and the run's entry for the PR adds `probability` and `"compared": "probability"`. A
  remembered verdict, a piece kept from an earlier head, `bench` and `policy` read a stored raw score
  through the same points, so none of them can disagree with `review` about whether a review passed.
  `policy` recommends the points from eval results. Unset (the default), the raw score is compared and
  nothing is said or stored differently.
- A finding with no `[blocking]` or `[minor]` label is filed as minor and marked as unlabelled.
- Nobody answered, or JEV gave no number: exit 3. Neither is ever a pass.

**Pieces.** A diff over `limits.diff_bytes`, or one no reviewer answered on, is cut into pieces of
at most `limits.piece_bytes` (`pieces.cut`, a source file with its tests) and `judging.py` takes
up to `review.lanes` (4) of them at the same time.

- Each piece leads with its scope note (piece N of M, the others are reviewed separately, report
  nothing outside the piece as missing) and carries the list of every changed file with a line on
  what each holds.
- Each piece is reviewed and scored on its own. The PR's score is its lowest piece score, and a
  blocking finding in any piece fails the PR.
- A blocking finding about a file that is only in another piece is asked again once, against that
  file's piece, before it counts. Seen again, it stands. Not seen there, it is `disputed` and does
  not block.
- A later round asks only about the pieces that did not pass, each of a reviewer that has not answered
  on that piece in an earlier round, a second look included. One that answered only on other pieces can take it. When a piece
  has nobody new left, the outcome is `unsure` and the reason names the piece.
- A reviewer that gave no answer on one piece is asked last by the pieces that start after that, so a
  slow one costs its time limit once per lane and not once per piece.
- While every reviewer answers, the same answers give the same outcome with any number of lanes. After
  a reviewer gives no answer, timing decides which pieces had already started and so who is asked first
  about the rest. That can change the outcome. Each proof gets its own work tree. No reviewer or no score in one lane still stops
  the review with exit 3 and no status; the lanes in flight finish first, and no new piece starts.
  Ctrl-C stops the commands every lane runs. A lane's progress lines name the piece and the finding
  (`piece 3, finding 1: proving blocking finding 1 of 1`). `review.lanes` 1 is one piece at a time.
- Only what changed is reviewed again. A piece that passed is remembered by the same kind of
  hash of its own lines, in the run row of the ledger (`pulls[].pieces`). A piece that did not pass
  is kept there as 0, which forgets an older pass. On a new head, a piece
  with the same hash is kept with its score and not sent again, so a fix to one file sends one
  piece back, not all of them. The comment says which pieces were kept, and `--json` has `reused`.
  The memory is this machine's own ledger: a runner that starts with an empty one reviews every
  piece. When every piece passed before, all are reviewed, because a verdict needs a review.
  `--force` keeps nothing.
- When nobody answers on a piece either, the diff is cut once more, to half the size, also when that
  gives as many pieces as before. Only when it gives the very same pieces is nobody asked again. Nobody
  answering on those is exit 3 with no status. A model that is signed out or out of credits is
  never asked again with less: that is a skip, not a size problem.

**Proof.** `src/cmem_push/proving.py` puts a blocking finding to the proof before it blocks. A
model from another family than the one that raised it is asked, through the model router
(`resolve.host`), to write a test that fails because of it. When the router serves the same family
twice, that model's test is used and the report says so. The test runs in a clean work tree of
the head with `commands.test`, or with `commands.proof` when that is set, and a time limit of 15
minutes.

Set `commands.proof` (for example `python3 -m pytest -q {files}`) on a slow suite: without it every
proof costs a whole test run, and can pass its time limit and stay `unproven`. It runs only the files
the model added, quoted for the shell in place of `{files}`, and a failure confirms the finding with no
check of whether the head already fails, since no older test ran. The trade: a new test that fails
only beside the rest of the suite is not noticed. A proof command the shell cannot start (exit 126 or
127) leaves the finding `unproven` and says so.

A failed run does not show the new test ran: a file that cannot be loaded, or a runner that stops
first, fails it too. With `commands.failures` set, a test has to fail by name, or the finding is
`unproven` and the report says no test failed by name. Without it a failure still confirms, and the
reason says only that the command failed with the new test, with no failing test named.
When the whole test command ran (no `commands.proof`), a failing name may be an older test the new
file broke, so the reason lists what fails with the file and passes without it, and does not say whose
test it is. Set `commands.proof` to have only the new test run.

| Result | When | What it means |
|---|---|---|
| `confirmed` | The new test fails (by name, when `commands.failures` is set), and the head's tests pass without it (with `commands.proof` set, only the new test runs, so this is not asked) | The finding blocks. The test is kept under `CMEM_PUSH_HOME/proofs/<repo>/<pr>/<head>/` |
| `disputed` | The test passes, or the model wrote none and said why | The finding does not block. The scorer is told it was checked and disproven, with the evidence, and is not shown the reviewer's summary, which was written before the check. The report lists it as disputed |
| `unproven` | No test command, no router, a timeout, a setup command that failed, a head whose tests already fail, a model that wrote no test and gave no reason on a `REASON:` line, or a test at an ignored path that cannot be told apart or shown to have run (see below) | The finding blocks, as it would without a proof, and the report says why no proof was made |

The terminal output gives the same reason as the comment. When the model writes no test, only its `REASON:`
line is kept: the rest of its answer can hold notices of the machine it ran on, and the comment is public.

A head whose own tests already fail can still prove a finding when `commands.failures` is set: the new
test has to fail under a name that is not among the failures without it, twice in a row. Anything less
is `unproven`, so a blocking finding there is never dropped on a guess. A run that does not finish in
the time limit is neither a pass nor a failure: the finding is `unproven` and the report says which run
did not finish. `commands.setup`, when the repo sets it, runs in the work tree before each model is
asked. A link the model adds is not followed.

The model is told to use a path git does not ignore. A test it leaves at an ignored path is still found:
the one ignored file it names in its answer, or that has a test's name or folder and the file ending of a
test on the head, outside `paths.generated`. What the setup command made never counts. With several
possible tests, or one beside a test git does see, nothing tells which is the test and the finding is
`unproven`. So is one whose ignored test was in a whole `commands.test` run that passed, because runners
skip ignored places, and one where the only new file has a test's name or folder but another ending. Caches
(a folder with a `CACHEDIR.TAG`), binary and empty files do not count. If test runs here leave text files
such as logs among the tests, list them in `paths.generated`. An ignored file elsewhere that the answer does
not name is taken for what a run left.

Only files the model added are run: anything it changed in an existing file is undone first, even
when it staged or committed the change, so its own fix cannot make its test pass. A proof runs the
PR's own code, so for a head on a fork it is not made: the finding stays `unproven` and blocks, and
the report says so. Set `CMEM_PUSH_PROVE_FORKS=1` on a runner that may run a fork's code (one that
holds no credentials worth taking) to prove those findings too. With a score under the threshold and no finding that blocks, the
next round asks a different reviewer.

**The verdict.** `src/cmem_push/verdicts.py` holds the result of one PR's review and publishes it.

- The `cmem-push/review` status goes on the PR's head: `success` for a pass, `failure` otherwise.
  Its description says why in at most 140 characters and always ends with `diff:<hash>`, a
  16-character hash of the change that was reviewed.
- One PR comment lists each round with its reviewer, model, how the reviewer was chosen, score and
  finding counts, then every finding with its ledger id, then what the review used: the repo rule
  files read and skipped, the lessons given and the sources that were down, the threads already on
  the PR, the models skipped or timed out this run, and the JEV calls and cost.
- With `review.hosted` on, a second comment, `/devin review`, asks for Devin's hosted review.

### stage

`cmem-push stage` lands every open pull request that is ready on the base branch, one at a time,
lowest number first. `cmem-push stage --dry-run` only says which would land and why each other one
would not. A dry run changes nothing, so anyone who can read the repo can run it. A real run needs
write permission: an account that may only read is stopped with exit 3 before anything is touched.

Each merge is pinned to the head commit that was checked (`gh pr merge --match-head-commit`), so a
commit pushed after the checks is never merged. `stage` and `promote` need Node to decide (see
[Development](#development)); without one they stop with exit 3 and change nothing. The method is `merge.method`, and for a squash
`merge.subject` is the title format: it may name `{title}`, `{number}` and `{author}`. `stage` never
uses an admin bypass. A merge GitHub refuses (a missing approval, a head that moved) is a skip with
GitHub's reason, and the rest of the queue still lands. After a merge the run writes a `landed`
record and one comment on the pull request. The comment says the change is on staging and reaches
users at the next promotion. It never says released.

A pull request is ready when all of these hold:

- it targets the base branch, is not a draft, and has neither the `hold` nor the `parked` label;
- GitHub says it can be merged. A conflict is left for `resolve`. "Unknown" is asked again three
  times, a few seconds apart, before it is reported;
- its head commit has at least one check, and none is failing, still running or waiting for a
  maintainer's approval. A commit status from other CI counts as a check; this tool's own
  `cmem-push/` statuses and its own scheduled runs do not (see [Schedules](#schedules));
- the newest `cmem-push/review` status on that same commit is a success set by a trusted account:
  an admin on the repo, or a login in `review.trusted_reviewers`. A status from anyone else is
  named in the report and does not count.

The CI account. The hourly `to-staging.yml` sets `cmem-push/staging` as the account the workflow
runs as, and `promote` reads it the next day; `pr-check.yml` sets `cmem-push/size` and the promote
workflow `cmem-push/preflight`. `stage.ci_account` names that account (`init` writes
`"github-actions[bot]"`, the account GitHub's own workflow token posts as; if the workflows use a
`CMEM_PUSH_TOKEN`, name that token's account instead). Its statuses are trusted for
`cmem-push/staging`, `cmem-push/preflight` and `cmem-push/size` only, never for `cmem-push/review` or
`cmem-push/integration`, even when the same login is an admin or listed in `review.trusted_reviewers`.
The account is matched on the creator login GitHub reports for the status, not on anything written in
it. Empty, the default, trusts nobody extra. What this trades: anyone who can run a workflow in the
repo can set those three statuses, which is no more than a collaborator can already do by pushing to
the branch on a repo without branch protection. A review still has to come from an admin or a listed
reviewer.

Stacks. A pull request whose base is another open pull request's head branch is stacked on it. The
parent lands first, and the report shows the child as landing after it, once it is retargeted to
the base branch. A pull request that cannot land holds up only what is stacked on it: the rest of
the queue goes on. That holds for a parked one too, and its line says why it was parked when this
machine's ledger knows (the note of its last `blocked` record). Pull requests stacked in a loop
are reported and never land.

Our own drafts. `pr --split` opens every part after the first as a draft, so nobody reviews or lands
it by mistake before the part under it is in. `stage` marks such a part ready for review right before
it lands it, in the same run, bottom of the stack first. That is a draft from a branch of this repo
named `<branch>-part-<k>` with k of 2 or more, whose description holds the block `pr` writes, and that
is ready in every other respect. Any other draft stays a draft: one from a fork, one with the `hold`
label, a part 1, and one a person opened. A part of ours that is held by something else stays a draft
too, and the report says what holds it. `review --all` reviews such parts though they are drafts.

`cmem-push status` lists what is parked and why. GitHub's `parked` label says which pull requests
are, since a person takes the label off to put one back in the queue. The reason comes from this
machine's ledger, or else from the review status on the head. When GitHub cannot be read, the list
is what the ledger remembers and a warning says so. The command still exits 0.

Version 2 rules. A pull request that GitHub's facts would let through is then held to the rules a
script can check, before anything is changed:

- Triage. When the repo names its own `triage.verdicts`, only a pull request whose last triage
  verdict has `next: land` lands. With the default verdicts no triage verdict is asked for.
- `paths.forbidden`: a pull request that changes one of these files does not land.
- `paths.protected`: it lands only when its author is an owner of every protected file it changes,
  or its state is `approved`: a later `triaged`, `finished`, `skipped` or `incident` record keeps it, any
  other record ends it. The approval counts only for the commit it was given on, so a new commit needs
  a new one.
- One branch (`base` equals `production`): a pull request that changes a path in `database.watch`
  also needs a `cmem-push/preflight` status on its head, from an account `stage` trusts.

The path rules read the files a pull request changes from its head, which is fetched into
`refs/cmem-push/pr/<number>` and never checked out. Nothing is fetched for them when none is set.

Every reason GitHub's facts give is listed, not only the first. When those give none, every reason
the version 2 rules give is listed. The report also names the pull requests that still
have no review status, because `stage` never asks a model: reviews are done by `cmem-push review`
on a person's machine. Check runs that a maintainer must approve are listed and never approved.

Credit. After each merge `stage` reads the base and checks that the contributor kept the credit.
What it compares depends on `merge.method`: the second parent of a merge commit is the head that
was checked, a squash commit is credited to the pull request's author, and each rebased commit has
the author of the commit it came from. A mismatch is an incident: it is recorded, said on the pull
request, and the run stops with exit 1. Every later run looks
again first. When the credit is right, or the commit is no longer on the base, the run closes the
incident and goes on. While the cause is still there the run lands nothing and exits 1, because
`promote` moves nothing to users while an incident is open.

A merge that could not be read back (GitHub stopped answering right after it) is held the same way,
because nobody has seen yet whether the credit is right. That run exits 3 and says nothing on the
pull request, and the next run settles it. When `gh` reports an error on a merge GitHub did do, the
pull request counts as landed. When `gh` reports an error on a merge and the read-back after it fails
too, nobody knows whether it merged, so it is held the same way: an incident, exit 3, and the next
run looks again. If that pull request in fact never merged, the incident stays open until an admin
closes it.

When the cause will not go away (the commit stays as it is and the people involved accept it), an
admin closes the incident and says why: `cmem-push stage --close-incident 7 --why "..."`. The reason
is kept in the ledger with who closed it. Write access is not enough, and the command does nothing
else. A closed incident is not taken up again from the status it left on staging.

Staging stays green. Before anything lands, `stage` reads the checks on the tip of the base branch.
While one is failing it lands nothing, exits 1, and names the commit the red streak began with and
the pull request it came from, traced back along the branch (ten commits at most). Checks that are
still running do not hold the queue. The next run looks again, so a fixed or rerun check lets the
queue move without anyone telling `stage`.

An incident also holds a machine that never saw it. The run that hits one leaves
`incident on #N: ...` as the `cmem-push/staging` status on the base tip. A later run on another
machine, or on a CI runner that starts with an empty ledger, reads that status (from a trusted
account only), writes the incident into its own ledger and looks at it again like any other.

After the last merge. `stage` then runs `deploy.staging`, `deploy.smoke.staging` and
`gate.after_stage`, in that order, in a clean work tree of the new tip of the base branch, and sets
the `cmem-push/staging` status on that commit. The first command that fails stops the rest, the
status is `failure` with the command's name and its last line (a line that looks like it holds a
secret is left out), and the run exits 1. A command that
could not run sets `error` and exits 3. With none of the three set, the status still says what
landed. After an incident the status is `failure` and nothing is deployed. When nothing landed and
the tip already has a `cmem-push/staging` success from an account `stage` trusts, there is nothing
to do. A tip with no such status, or a failed one, is tried again on every run, so a deploy that
failed once is retried without anyone asking. A dry run runs none of this and says what it would run.

`--json` prints one object with `ready` (a dry run), `landed` (a real run, each with its `commit`),
`skipped` (each entry with its `reasons`), `needs_review`, `waiting_approval`, `warnings`,
`incident` (the one this run hit, or null), `incidents` (still open), `closed_incidents`,
`retargeted`, `restacked`, `could_not_check`, `staging` (the status this run set, or null), `ci`
(whether CI was started on the base tip, or null) and `red` (what is failing on the base tip, or null).

Retargeting. Contributors open pull requests against the production branch. When the repo has a
staging branch, `stage` points a ready one at the base branch before it merges it (`stage.retarget`,
on by default; off, it is skipped for its target). Such a pull request is judged as it will be once it
is moved: the path rules read what it changes against the base, and a conflict with production alone
does not hold it. A dry run judges it the same way, asks git whether it conflicts with the base, and
moves nothing. One that merges into production but conflicts with the base is still moved by a real
run, then skipped, so that `resolve` finds the conflict there. A pull request stacked on one that just landed is
pointed at the base the same way and judged again there, so with `merge.method` `merge` a whole
stack lands bottom up in one run. The head commit does not change, so the checks and the review
still stand, and after any move GitHub is asked again whether it can be merged and the path rules are
read again. One that then conflicts, or that a path rule then holds, stays on
the base branch, is skipped, and says it was moved. A pull request that is not ready is never moved.

Trial merge. A pull request's checks ran on its head, and the base may have moved since. Before a
real run sends one to GitHub it tries the merge in a clean work tree and runs `commands.typecheck`
and `commands.test` on what the merge would leave. A failure is a skip that names the command and
what it said. Nothing is run when the head already holds the base tip, or when the merge leaves
exactly the head's own files: the checks saw that already. With `commands.baseline` on, a test that
already fails on the base tip does not count; those failures are found once per base commit and
kept in the ledger. A test command that stops at its first failure (`pytest -x`, `--maxfail=N` and
the like) gets no such pass: a failing trial run is a skip that names the flag, because the run
stopped before the tests after that failure ran. A command that could not run (not found, or over 30 minutes) is never a pass:
that pull request is skipped, the rest of the queue goes on, and the run ends with exit 3. The
whole test command is run, because there is no general way to run only a pull request's own tests.
With `stage.test_parts` above 1 (the default is 1) that command runs in that many parts at the same
time, each in its own work tree of the merged files. `commands.test_split` is the command that
prints the files of one part: `{part}` and `{parts}` are filled in, and the files are added to the
end of `commands.test`. The `FAILED` lines of every part are read together, so the comparison with
the base is the same as for one run. Each pull request is still tried on its own, after the one
before it has landed. A dry run tries no merge. In CI the runner needs whatever these commands need: this repo's
`to-staging.yml` installs pytest, and the copy `init` writes has a comment where your install step goes.

Restacking. A squash or a rebase writes new commits for what landed, so the pull request stacked on
it no longer sits on the base and a plain merge would conflict on every line both touched. `stage`
restacks it: one new commit on the pull request's own branch, with the old head and the base tip as
its parents. The branch is never rewritten and never force-pushed, and a branch someone pushed to
in the meantime is left alone. The new head needs its checks and its review again, so that pull
request lands in a later run. A restack that conflicts changes nothing and is left for `resolve`.
A fork's branch is not ours to push to and is not restacked. The machine that runs `stage` needs a
git identity (`user.name` and `user.email`) for that commit.

For `bench`, every `stage` and `promote` run records three things in its ledger detail: `scheduled`
(a schedule started it: `CMEM_PUSH_SCHEDULED=1` or a GitHub schedule), `dry_run`, and `nothing_to_do` (the run ended without finding any
work). A run held by an incident or by a red base branch had work it could not do, so it does not
count as having nothing to do.

The stage and promote tests run against `tests/fakes/stage_hub`, a stand-in for GitHub behind the
`gh` command. It keeps pull requests, checks and statuses in a file, reads heads from the test's
bare origin, and really merges there, so a test sees what a merge leaves behind. It refuses a repo,
commit, pull request, issue, workflow or base branch it does not have, and a write to a read-only
endpoint, as GitHub does, so a test cannot pass when a command asked about the wrong one.

### preflight

`cmem-push preflight` checks staging against production before a promotion and answers three
questions: is the schema right, will the data migrate, and what could fail. It prints the report,
sets the `cmem-push/preflight` commit status and exits 0 (can go), 1 (something blocks) or 3 (a
check could not run). `database.engine` picks how the database is checked: `sqlite` (migration
files, rehearsed in full), `postgres` (migration files and live drift through `psql`) or `app`
(migrations that are code, rehearsed with the repo's own commands).

```sh
cmem-push preflight                      # origin's staging against origin's production
cmem-push preflight --pr 7               # one pull request's head against production
cmem-push preflight --from main --to v1.4.0   # any two refs, read-only
cmem-push preflight --no-publish --out report.md
cmem-push preflight --review             # the combined review: sets cmem-push/integration
cmem-push preflight --review --force     # the same, asking about every piece again
```

| Way of running | What is checked | Where the status goes |
|---|---|---|
| no flags | `origin/<base>` against `origin/<production>`, both fetched first | the staging head |
| `--pr N` | the pull request's head as it would be once merged into production | the pull request's head |
| `--from A --to B` | ref `A` as the candidate, ref `B` as production; nothing is fetched | nowhere |

- In a repo with one branch (`base` equals `production`) there is no staging to check, so plain
  `preflight` is a usage error (exit 2) that tells you to name a pull request with `--pr`.
- `--no-publish` runs every check and sets no status. `--out FILE` also writes the report to a file.
- Before any work the command reads what the person running it may do on the repo. Someone who
  cannot write still gets the full report and the exit code, and nothing is posted. A permission
  that cannot be read is exit 3.
- A run that ends with exit 3 sets no status at all, neither success nor failure. If the checks ran
  but the status could not be set, the report is still printed and the run ends with exit 3.
- `--pr` refuses a pull request that is not open (exit 2), and stops with exit 3 if the head moved
  while it was being fetched.
- With `--json` the one object on stdout holds `ok`, `blocking`, `warnings`, `sections`, `from`,
  `to`, `status` and `summary`; the report text goes to stderr.

**The combined review.** When two pull requests on staging changed the same file, `promote` also
wants a `cmem-push/integration` success, because each was reviewed alone. `preflight --review` gives
it: in place of the checks, it reads the commits production does not have as one diff and has it
reviewed adversarially by the same code as `review` (a reviewer outside the author's model family,
blocking findings put to a test before they block, the same merge score, asked about production).
The status goes on the staging commit that was read, so a commit that landed in the meantime needs
its own review. It needs models, so run it on your machine; CI never runs it.

- Pass sets `success`, a blocking finding or a low score sets `failure` (exit 1), and with no reviewer
  or no score it stops with exit 3 and sets nothing.
- `promote.hold_on` says which findings hold a release. `"any"`, the default, is every blocking finding
  that a test confirmed or that could not be tested. With `"serious"`, a confirmed finding holds only when
  it could merge or promote something it should not, lose or overwrite data, expose a secret, or stop
  `stage`, `preflight`, `promote` or `install` from working. JEV is asked which, and an unsure answer
  holds. Every other confirmed finding is filed as a GitHub issue, with its test, and the release goes
  ahead. The status and the report say how many known findings it carries and name the issues.
- **The risk of `"serious"`: a finding can be judged minor and not be.** Read the issues it files soon after
  the release. The four harms fit a repo whose code does releases. In a web shop, a broken checkout is none
  of the four and would go out as an issue. `review` of a single pull request ignores the setting.
- An issue is filed once: while it is open, later reviews point to it. If you close it and the
  file it names is unchanged, the next review files it again. If the fix was in another file, run that
  review with `--force`.
  When an issue cannot be filed the run stops with exit 3. `--no-publish` files none and lists what it would.
  The issue text leaves out home folders, email addresses and the name of whoever ran the review.
- A diff that matches a secret pattern is sent to no model; the review fails and says where.
- The report names the pull requests, the files more than one of them changed (see
  `promote.overlap_ignore`), and each finding. `--no-publish` sets no status; `--pr`, `--from` and
  `--to` do not go with `--review` (exit 2).
- A big diff is reviewed in pieces, up to `review.lanes` at a time. The run remembers which pieces passed, even when the review
  fails, so the next `preflight --review` only asks about pieces that are new or changed. A piece
  that had a blocking finding is asked again, and a run that stopped with exit 3 before it had a verdict remembers nothing.
  The report says how many pieces were asked and how many were carried from an earlier run, so a
  carried pass is never read as a fresh one. `preflight --review --force` reviews every piece again.
- A small fix changes only the piece it is in. A bigger one can push a file into the next piece, and
  then the next piece or two are asked again too.

**The check.** `preflight.run_preflight(config, from_ref, to_ref)` is what the command and `promote`
both call. It takes the candidate (staging) and production, and returns a report with four
sections: what was checked, "Is the schema right?", "Will the data migrate?" and "What could fail?".
Anything in its blocking list fails the gate.

1. Both refs are resolved to commits. The same commit on both sides passes with nothing to promote.
2. Production must already be part of the candidate, because promotion is a fast-forward. If it is
   not, that blocks and nothing else is checked. A pull request is different: with `merge=True` a head
   that production has moved past is read as its merge into production, so a migration added to
   production in the meantime is not mistaken for one the pull request removed. A merge with
   conflicts blocks.
3. The engine in `database.engine` runs. For `sqlite` and `postgres` the migration set is compared
   first, then comes the `sqlite` rehearsal with its live checks or the `postgres` drift check. The
   `app` engine checks out both sides and rehearses with the repo's own commands.
4. `.env.example` on the candidate is compared with production's. A setting only the candidate
   declares is a warning that names it, because the tool cannot see whether production has it set.

Settings it reads from `database` in `.cmem-push.json`:

| Key | What it does |
|---|---|
| `migrations` | The folder of `.sql` files. `""` means the repo has no database and nothing is checked. A folder that is on neither side passes with a warning; one that is gone from the candidate blocks. |
| `seed` | A SQL file in the repo that adds rows before the rehearsal. Read from production, so it fits production's schema. A file that is on neither side is a config error (exit 2). |
| `data_checks` | Tables that are allowed to lose rows. |
| `production_url_env`, `staging_url_env` | Names of the environment variables that hold each live database. Not set means that database is not read, and the report says so. |
| `snapshot` | A real database file to rehearse on a copy of (`sqlite`, when the production variable is not set, and `app`). The setting is committed for everyone, so a machine that does not have the file gets a warning and a rehearsal on seeded data, not a blocked run. |
| `rehearse`, `version` | For `app`: the `setup`, `open` and `seed` commands, and the file and pattern that hold the schema version. |
| `applied` | A query that lists applied migrations, one per row. `postgres` has a default; `sqlite` checks applied migrations only when this is set. |

Everything is read from git objects and copied into a temporary folder that is removed afterwards.
Nothing is written to a real database. A ref that is empty or starts with a dash is refused, and a
file git lists but cannot read is an error (exit 3), not a missing file.

**Database files.** Every sqlite check reads a database through `engines/dbfile.py`.

- A real database is only ever opened read-only. A copy of it is made with sqlite's backup API, which
  also reads the rows still waiting in the write-ahead log. A plain file copy can miss them. A copy
  never replaces a file that is already there.
- Two databases are compared by what they are made of, not by their `CREATE` text: columns with their
  type, default and keys, foreign keys, unique constraints, indexes, triggers and views. A table that
  was changed with `ALTER TABLE` equals a freshly created one when it really is the same.
- A missing or different table, column, key, index, trigger or view blocks. Columns in a different
  order, or a `CREATE TABLE` text that differs while the columns and keys read the same (a changed
  `CHECK`), is a warning.
- Rows are counted per table, each table gets a content hash that ignores row order, and sqlite's
  `integrity_check` and `foreign_key_check` are turned into plain sentences.

**The migration set.** `engines/migrations.py` reads the migration files of a git ref: the `.sql`
files directly in `database.migrations`. It reads git's own copy, so a file you have not committed
changes nothing. Comparing production's set with the candidate's gives the pending migrations and
blocks on three things:

- a migration production already ran is missing from the candidate;
- a migration production already ran was edited (put the change in a new migration);
- a new migration sorts before one production already ran, so a tool that runs them in order would
  skip it.

Migrations run in the order of the number their name starts with (`9_a.sql` before `10_b.sql`), and
names without a number run by name. When that order and plain name order disagree you get a warning
to pad the numbers. A folder that is not there at a ref is told apart from a folder with no
migrations, and a ref git does not know is an error (exit 3), never an empty set.

**The sqlite rehearsal.** `engines/sqlite.py` tries the upgrade on scratch files before production
gets it:

1. A is production's database: its migrations run on an empty file, then the seed data is added.
2. B is a copy of A. Foreign keys are switched on and the pending migrations run on it.
3. C is built fresh from all of the candidate's migrations.

It then blocks when:

- a pending migration fails on the rows A holds (a unique index over duplicates, a `NOT NULL` column
  with no default, a broken foreign key), or leaves a transaction open;
- B does not match C;
- a table has fewer rows in B than in A, or is gone. Name the table in `database.data_checks` when
  that is meant;
- `integrity_check` or `foreign_key_check` finds something in B that was not already in A. A problem
  A already had is a warning, because promoting does not make it worse.

A migration may not `ATTACH` another database file, so the SQL under rehearsal cannot reach outside
the scratch folder. With no seed the migrations still run, but on empty tables: you get a warning and
"will the data migrate?" is answered "not known". When production's own migrations or the seed
cannot run, the rehearsal could not start and the result is exit 3, not a failed gate.

**Real databases (sqlite).** When the rehearsal is given the production database, A is a copy of it
instead of a seeded build, so the migrations meet the rows they will really meet. The copy is taken
once, read-only, with the backup API, and the real file is never written to. A database URL is read
as a file: a plain path, or `sqlite:` or `file:` in front of one (`sqlite:///var/data/app.db` is
`/var/data/app.db`). A relative path is inside the repo. A URL for another kind of database is a
config error (exit 2), and the URL itself is never printed.

Two live checks come with it:

- Production's live schema against what production's migrations build.
- Staging's live schema against what the candidate's migrations build.

Something the migrations define that the live database lacks, or has differently, blocks. Something
only the live database has, such as the table a migration tool keeps its own records in, is a
warning. Drift that production already had is reported once and is not blamed on the upgrade. A hand-made
index that makes a new `CREATE INDEX IF NOT EXISTS` do nothing is caught, because the upgraded copy
then differs from a fresh build. A live database that cannot be read is exit 3.

**postgres.** `engines/postgres.py` reads a live postgres database through `psql`, and only to ask
which migrations it has applied. The answer is compared with the ref that database should be at:
staging with the candidate's migrations, production with production's. A migration the database
applied that the ref does not have blocks, and so does one the ref has that was never applied.

- The query is `database.applied` in `.cmem-push.json`, one applied migration per row in the first
  column. Without it the query is `SELECT version FROM schema_migrations ORDER BY 1`. A value
  matches a file by its number however it is padded (`2` and `0002` are `0002_posts.sql`), by its
  name, or by its name without `.sql`.
- `psql` runs that one query inside a read-only transaction. A password in the URL is passed in
  `PGPASSWORD` and not on the command line, and neither the URL nor the password is ever printed.
- A database whose URL is not set is skipped, with a warning that says which variable is missing. A
  URL that is set and cannot be read is exit 3: `psql` missing, a refused connection, a failed query
  or no answer within 60 seconds. `CMEM_PUSH_PSQL` names another `psql` binary.
- The migrations are not rehearsed. There is no copy of a postgres database to run them on, so the
  report says "not known" to "will the data migrate?" and warns that they should run on staging first.

**The app engine.** `engines/app.py` is for repos whose migrations are code that runs when the app
opens its database, so there are no `.sql` files to compare. It works on two clean checkouts, one of
production and one of the candidate, and runs the commands in `database.rehearse` inside them. Each
command gets `CMEM_PUSH_DB`, the path of a scratch database file.

1. `setup` runs once in each checkout (install dependencies, build).
2. A is production's database: `open` with production's code, then `seed`. With a real database to
   start from, A is a backup-API copy of it instead and no command ever opens the real file.
3. B is a copy of A, opened with the candidate's code. That is the upgrade, and it must exit 0.
4. C is a fresh database made by the candidate's code.
5. B must match C. No table may have fewer rows in B than in A unless `database.data_checks` names
   it, `integrity_check` and `foreign_key_check` must find nothing new in B, and `user_version` must
   not go down.
6. The downgrade guard: a copy of B is opened with production's code, because an older build can
   meet a newer database (a rollback, or two installs sharing one file). It passes when the old code
   refuses the database with a non-zero exit, or opens it and every table keeps its rows. Rows lost
   after a clean open block. A table that kept its row count but whose content changed is a warning.
7. The version check, when `database.version` names a file and a pattern with one number group: if
   a fresh database from the candidate's code differs from a fresh one from production's code, the
   number must be higher on the candidate. A production that has no number yet counts as lower. A
   candidate whose number cannot be read is exit 3.

An upgrade that exits non-zero blocks, with the last lines it printed (output that looks like a
secret is withheld). A step that could not run is exit 3 instead: `setup` or `seed` failing,
production's own code failing to make its database, a command that exits 0 without leaving a
database, or a command that runs past its time limit (30 minutes for `setup`, 10 for the others).

The commands run the candidate's code, so they are kept away from real data: the variables named in
`production_url_env` and `staging_url_env` are unset for every one of them, and `CMEM_PUSH_DB` is the
only database they are pointed at. They still see the rest of the environment, so run `--pr` for a
pull request from someone you do not know on a machine that holds no secrets.

The two checkouts are git worktrees in a temporary folder, made from the commits themselves, so a
file you have not committed is not in them. They are removed when the run ends, also when it ends in
an error. For a pull request that production has moved past, the candidate's checkout holds the
merge result. A repo like this is set up so:

```json
"database": {"engine": "app",
  "rehearse": {"setup": "npm ci", "open": "node scripts/open-db.js", "seed": "node scripts/seed-db.js"},
  "snapshot": "~/.myapp/app.db",
  "version": {"file": "src/db/schema.ts", "pattern": "SCHEMA_VERSION = (\\d+)"},
  "data_checks": ["sessions_cache"]}
```

### promote

`cmem-push promote` moves the production branch to the staging commit that passed every check, and
to no other commit. `cmem-push promote --dry-run` checks the same things and says what would move.
A dry run changes nothing, so anyone who can read the repo can run it.

Who may promote. The schedule promotes on its own: a run counts as scheduled when
`GITHUB_EVENT_NAME` is `schedule`, and the account it runs as needs write permission. Any other
real run has to say `--manual`, and `--manual` is for an admin of the repo. Anything else stops
with exit 3 before a thing is read.

What has to be true. The two commits are read once and pinned, and everything after is about those
two commits, not about branch names that can move:

- production is an ancestor of the staging commit. If production has commits staging does not,
  nothing moves until they are in staging;
- no incident is open (see `stage`);
- the staging commit has a `cmem-push/staging` success from an account `stage` would trust;
- at least one check ran on the staging commit and every check is green: none failing, none still
  running;
- two pull requests that changed the same file were reviewed together. Each one was reviewed alone, so
  when two or more in this promotion touch one file, the staging commit also needs a
  `cmem-push/integration` success from a trusted account (set by `cmem-push preflight --review`). With
  `promote.hold_on` `"serious"` that success may carry known findings. Its text names their issues, and
  `promote` prints it.
  Files that match `promote.overlap_ignore` (default `["README.md"]`, which every pull request
  updates) or `paths.generated` are not counted as shared. With no overlap the report says it is not
  needed. A commit that came from no merged pull request is named as a warning;
- preflight passes. `promote` loads `cmem_push.preflight` only at this point and calls
  `run_preflight(config, <staging commit>, <production commit>)`. If it cannot be loaded the run is
  blocked (exit 3), never passed. A real run writes the result as the `cmem-push/preflight` status
  on the staging commit;
- neither branch moved while this was checked. If one did, the run stops and the next run checks
  the new commit.

Every reason is listed and a refusal changes nothing (exit 1). Then production is moved to the
pinned commit as a fast-forward, with a lease on the commit production was pinned at, so a branch
that moved in the last second is not overwritten. Nothing to promote is exit 0. In a repo with one
branch (`base` equals `production`) a merged pull request is already in production, and `promote`
says so and exits 0.

Backup. When the variable named by `database.production_url_env` is set and the engine is not
`postgres`, it names the real sqlite production database. `promote` copies it before production moves,
with sqlite's backup API, checks the copy, and keeps it under
`CMEM_PUSH_HOME/<channel>/backups/<owner>__<repo>/` where only you can read it. The name holds the
time and the commit production was on. If the database is not on this machine or cannot be copied,
the run stops with exit 3 and nothing moves. Backups are never deleted for you. A postgres database
is not backed up here.

Tag. The promoted commit is tagged with `promote.tag`, a time format filled in with the UTC time
(`prod-20260102-030405`). An empty string means no tag. An existing tag is never moved. If the tag
cannot be pushed, production has already moved: the run says so and exits 1.

Deploy. In the same run, `deploy.production`, then `deploy.smoke.production`, then `promote.after`
run in a clean work tree of the promoted commit, stopping at the first that fails. What
`promote.after` prints is shown, so it can be a reminder of a step a person still has to take. A
command that fails is exit 1 and one that could not run is exit 3, and both say that production
moved. Nothing is rolled back. The ledger keeps the promotion as unfinished, and the next run on the
same machine backs the database up and runs the commands again, even with nothing new to promote. The
workflows keep the ledger between runs in the Actions cache (see [Schedules](#schedules)), so the next
scheduled run sees it too. A run whose ledger started empty says so and cannot know this: there,
rerun the deploy by hand or land a fix and promote that.

Issues. Last, `promote` lists the issues the promoted pull requests named, by GitHub's link or by
words like `Fixes #12` in the description, and says which are still open. GitHub may need a moment
to close one after the push. If they cannot be read that is a warning: the promotion stands.

`--json` prints one object with `refused` (the reasons), `would_promote` or `promoted` (`from`, `to`,
`commits`), `preflight` (the report), `prs`, `overlap` (shared paths with their pull
requests), `issues`, `backup` (a path), `tag`, `ran` (the production commands), `after` (what
`promote.after` printed), `failed` (what went wrong after production moved), `would_run` (a dry run)
and `warnings`.

### triage

`cmem-push triage [--pr N ...] [--author LOGIN] [--limit N] [--comment] [--apply]` takes stock of
the open PRs into the base and production branches and says what should happen to each. Without
`--apply` it changes nothing on GitHub: it reads, asks for a verdict where one is missing, records
it and prints a table.

```
PR   author  verdict     conf  edit  mergeable  CI         reason
#7   octo    REWORK      0.93  yes   MERGEABLE  green (1)  right fix, no test.
#9   ann     (held)            no    MERGEABLE  green (2)  held since 2026-12-01: waits for the release; no new activity
```

- Each settled verdict is one `pr_actions` row: action `triaged`, the verdict, JEV's confidence, the
  head SHA, and the reason with the numbered gap list. An unsettled one is a `blocked` row with
  both opinions.
- A verdict stands for the head it was given on. Run it every hour: only new PRs, new heads and
  blocked PRs whose head moved or whose author replied cost a model call. `--limit N` bounds how many PRs
  are sent to models in one run; the rest are listed and judged next time.
- `--comment` posts each new verdict as one comment on its PR. A verdict that stands is not posted
  again.
- In advisory mode (no write permission on the repo) it does the same and says so.
- Exit 0 when every PR it looked at was read and, where needed, judged. Exit 3 when a PR could
  not be read or no reviewer or JEV answered: those PRs get no row and are judged on the next run,
  and the rest of the run is not held up by them. Exit 2 for a `--pr` that is not open.

`--apply` carries out settled `close` and `hold` verdicts, including ones that stand from an
earlier run, so the usual order is: run `triage`, read the table, run `triage --apply`.

- It needs write permission on the repo. Without it the command exits 3 before any model is asked.
- A close posts one comment and then closes the PR. The comment gives the reason, cites the commit
  or PR that made this one unnecessary, and says how the author is credited, read from git and
  stated as it is: author of the carrying commit, named in a `Co-authored-by` line, their own
  commits on the base, part of the PR that replaces it under their own name, named there as author or co-author when it
  rewrote their work, or not credited. A commit with an empty author line is said to have no author name. No
  email address is posted. The branch is never deleted. A PR someone reopens is not closed again
  unless new commits bring a new verdict.
- A hold adds the `hold` label, which keeps `stage` from merging the PR, and records `held`. The
  PR is then left alone until someone records another action for it.
- `land` verdicts are left for `stage` and `finish` verdicts for `resolve`. A PR without a settled
  verdict is never closed or held.
- A close or hold that GitHub refuses is reported, the others still happen, and the run exits 3.

`--json` gives the same rows with every fact: `state`, `verdict`, `next` (`land`, `finish`, `close`,
`hold` or `block`), `confidence`, `reason`, `gaps`, `overlaps`, `may_edit`, `mergeable`, `ci` and
`landed`.

**Taking stock** (`cmem_push.triage_stock`). Every open PR gets a state from the last thing
recorded about it, so nothing that is done is redone:

| State | When | What triage does |
|---|---|---|
| `new` | nothing recorded, or the head moved since the last verdict | forms a verdict |
| `triaged` | a verdict is recorded for this exact head | keeps it and asks no model |
| `blocked` | the last row is `blocked` | looks again only if the head moved or the author replied since |
| `held` | the last row is `held` | leaves it alone and reports new commits and comments |
| `approved` | an owner signed it off | forms a verdict afresh, with protected paths allowed |
| `done` | the ledger says landed or closed, but it is open | says why, and looks afresh only if it has new commits |
| `incident` | `stage` recorded an incident | leaves it for `stage` |

The last row comes from this tool's own ledger or from the file named by `triage.import`, whichever
is newer. A `finished` or `skipped` row gives no state of its own, so the row before it counts. The import is a tab-separated ledger with the columns `ts pr phase action merge_sha
pr_author coauthors note` (Claude Mem's sweep ledger). It is read and never written. Only the PR
number, action, SHA and note are kept: author and co-author columns are dropped, and an email
address in a note is removed. Its actions map to `merged` → landed, `siloed` and `experimental` →
held; issue rows are skipped, and an action this tool does not know is named in the report. A
missing file is reported and read as no history. A file without `pr` and `action` columns, or a
path outside the repo, is a config error (exit 2).

**Already there?** (`cmem_push.triage_landed`). The PR head is fetched by the SHA GitHub names to
`refs/cmem-push/pr/<n>`. It is never checked out and nothing from it is run. A PR's changes count
as already on the base when one of these holds, tried in this order:

1. the patch-id of the PR's whole diff equals a base commit's, which is how a squash merge shows up;
2. base commits whose subject ends in `(#<n>)` for this PR change every file the PR changes and are
   no older than its newest commit (a subject alone is not evidence: the report names such a commit
   when it misses files, or when the PR got commits after it);
3. the head is an ancestor of the base;
4. `git cherry` shows every commit applied;
5. merging the head into the base in memory gives the base's own tree.

The commit that carried the change is named in the report, with the PR number in its subject when
it has one. Some commits applied and some not is reported as that, with the subjects of what is
left. Base patch-ids are kept in `patch-ids.json` beside the ledger, so a base commit is hashed
once. Two open PRs overlap by shared hunks, not shared files: two different fixes to one file
share nothing.

**Facts** (`cmem_push.triage_facts`). Before any model is asked, triage reads from GitHub and git:
author, draft, base, mergeable (asked again while GitHub answers "unknown"), whether maintainers may
edit the branch, the checks on the head, size without generated files and lockfiles, linked issues,
unresolved review threads, comments from maintainers, the `hold` label, which path groups the diff
touches, the other open PRs on the same files with the hunks they share, and whether the change is
already on the base. A failing check that also fails on the base is marked as not the PR's own, and
the CI summary still names it while other checks run. A read that fails is never reported as "none":
that PR is listed as not read, nothing is recorded for it, the other PRs are still judged, and the run
exits 3. Only when the list of open PRs itself cannot be read does the run stop there (exit 3).

**The verdict** (`cmem_push.triage_verdict`). One reviewer from the jury reads the facts, the PR
text, the repo's rule files as the base branch has them (`AGENTS.md`, `CLAUDE.md`,
`CONTRIBUTING.md` and `review.context_files`, never the PR's copy) and the diff. It names one
verdict from `triage.verdicts`, gives its evidence, lists the gaps when work is needed, and names
the PR it overlaps. JEV then answers one choice over the same verdicts from the facts and that
evidence. JEV agreeing with confidence at or above `review.threshold` settles it. Otherwise the
next reviewer looks, up to `review.max_rounds`. Still unsettled means no verdict: both opinions
are kept, and nothing is closed on it. A reviewer that says the PR can land and also lists something
that must change first settles nothing, even when JEV agrees: the next reviewer looks. A finding it
labels `[minor]` does not hold the PR back and is printed as a note; one with no label counts as a gap.

Two cases ask no model. A PR that touches a `paths.protected` path without an owner's sign-off
gets `triage.protected_verdict`. A PR whose diff, description, unresolved review threads or maintainer
comments match a secret pattern is sent nowhere and stays without a verdict until that is removed. All of
each is checked, also the part past what a reviewer is shown.

`triage` needs Node to settle a verdict (see [Development](#development)). Without one no model is asked,
nothing is recorded and the run exits 3. A pull request that asks no model needs none.

### resolve

`cmem-push resolve --pr N | --all [--push]` finishes a PR that cannot land as it is: its branch
conflicts with the base, it carries generated files, triage gave it a `finish` verdict with a gap
list, or review left open blocking findings (those are the gap list). Without `--push` the result
stays in a worktree and the report says what would be pushed; nothing is pushed or posted.

```
#7 finished in 1 attempt(s); would push 3f2a9c1 to fix/login (2 new commit(s), kept in ~/.cmem-push/dev/resolve/1a2b3c4d/pr-7)
#9 blocked after 2 attempts: test failed: tests/test_api.py::test_login | diagnosis: FILES: api.py ...
#12 nothing: nothing to finish: no conflict, no generated file, no open gap
```

- `--all` looks at every open PR into the base and production branches and works only on the ones
  with something to finish. It leaves a PR alone when its last record on the same head is
  `blocked`, `held` or `incident`, so a PR that could not be finished is not tried again every
  hour; a new commit by the author puts it back. `--pr N` works on that PR whatever its record.
- `--all --own` takes only PRs on a branch this tool may finish on its own: a branch of this repo
  that is not a person's draft (a later part of a `pr --split` stack counts, though it is a draft).
  A fork's PR and a person's draft are listed as skipped. The hourly run chooses with the same rule.
- A PR that touches a `paths.protected` path without an owner's sign-off is not worked on.
- Exit 0 when every PR ended finished or with nothing to do. Exit 1 when a PR could not be
  finished within `resolve.max_attempts`: the report gives the diagnosis and the failed checks.
  Exit 3 when no router or no model could be used (the remaining PRs are then not tried) or a
  PR could not be read. Exit 2 without `--pr` or `--all`, or for a PR that is not open.
- A diagnosis that names no file to change (`FILES: none`) finishes a PR only when nothing was
  left beyond what the worktree step already did (the base merged in, generated files put back).
  When gaps from triage or from blocking findings are open, the PR is `blocked` and the run exits 3:
  the report says "the model found nothing to change for N open gaps". With `--push` it gets the
  "could not finish" comment, never "finished on this branch", and `--all` does not try that head
  again.

`--push` delivers a result that passed every check. It needs write permission on the repo; without
it the command exits 3 before any model is asked.

- New commits go on top of the author's, on the PR's own branch (in this repo, or in the fork when
  maintainers may edit it; the fork is found under its own name, so a renamed fork works with
  `--all` too, and a fork that cannot be pushed to stops the run with exit 3). It is a plain push: never a force-push, never a rebase, never the base
  or production branch. The PR gets one comment of one to three bullets saying what was changed
  and why, and a `finished` record. The new head needs CI and a new review like any other commit.
- If the author pushed meanwhile, their commits are merged in and the gates and commands run
  again before the push. If their push already does the work, ours is dropped and nothing is posted.
- If maintainers may not edit the branch, the result goes to `cmem-push/pr-<n>` in this repo, which
  carries the author's commits unchanged. One comment says exactly what was changed and where,
  and the PR is recorded `blocked` until its author takes the branch or allows edits.
- A PR that could not be finished gets the diagnosis and the failed checks in one comment and a
  `blocked` record, and `--all` leaves it alone until it has a new commit.

`cmem-push resolve --instructions [--open-pr]` handles agent instruction files that contradict
each other or the repo, such as two files naming two test commands.

- It reads `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `CONTRIBUTING.md`, `.cursorrules`,
  `copilot-instructions.md` (at any depth) and `review.context_files` from the base branch.
- A model lists the contradictions, each as two files and two quoted rules. It writes the list to
  a file in a scratch worktree, because the router passes back only the start of a reply. A rule
  that is not an exact quote from its file is dropped and named in the report.
- Each claim is then checked without a model where it can be: `npm`, `pnpm`, `yarn` or `bun`
  scripts against `package.json`, `make` targets against the `Makefile`, and paths against the
  base branch. Nothing from an instruction file is ever run. The report says which side the repo
  supports, or that no check could settle it.
- `--open-pr` (write permission needed) rewrites the losing rule with the supported command or
  path, pushes `cmem-push/instructions-<base sha>` and opens one PR into the base branch. What no
  check could settle is listed in the PR and left alone. The rewrites are made in a fresh checkout,
  so nothing else the model changed, added or committed gets into the PR. A command or path that its
  own quoted rule does not spell out is never written into the other file.
- Each run is one `resolutions` row of kind `instructions`. Exit 3 when no model could be used or
  the model wrote no list.

**The worktree** (`cmem_push.resolve_tree`). The work happens in a clean worktree of the PR head
under `CMEM_PUSH_HOME`, on a detached HEAD. Your own checkout and every branch stay as they are.

- The base is merged in with a merge commit. Nothing is rebased, so the author's commits keep
  their SHAs and their author.
- Every `paths.generated` file the PR changed is put back to the base's version, and one the PR
  added is removed, in one commit. Each becomes a gap ("make this edit in its source"), so the
  edit is not dropped silently. A conflict in a generated file takes the base's copy without a model.
- Conflicts git cannot settle are left open for the next step, with the conflicted regions, the
  base commits that touched those files, and a record of every file git did settle on its own.

**The loop** (`cmem_push.resolve_loop`). Conflicts and gaps go through the same three steps, through
the model router (`route-model`, or `CMEM_PUSH_ROUTER`; `resolve.host` picks the host).

1. Identify. The router's model for diagnosis runs read-only on the conflicted regions or the gap
   list, the PR text, the repo's rules and the base commits behind the conflict. It answers with
   the files its plan changes, the plan and the cause.
2. Solve. The router's model for implementation applies the plan in the worktree. For a gap list
   it writes the failing test first. It does not commit; the tool does. For gaps the commit holds
   only the files the plan names. Any other change in the tree, such as a command's leftover, is
   dropped before the checks and named in the notes.
3. Verify, with no model: no conflict markers are left; the merge commit has the PR head and the
   base as its parents; every file git merged on its own is as git left it unless the plan named
   it, and no unnamed file is new; `paths.forbidden`, `paths.generated` and `paths.protected`
   hold; then the configured `lint`, `typecheck` and `test` commands pass. With
   `commands.baseline` on, a test that also fails on the base (run once per base commit and kept)
   does not count against the PR, unless the command stops at its first failure: then a failing
   run fails the attempt and names the flag, as `pr` does.

A failed attempt starts again from a clean state with the failure attached and the router told to
escalate, up to `resolve.max_attempts` (2). Each attempt is one `resolutions` row: kind (`merge`
or `gaps`), attempt, the models that diagnosed and solved, seconds, verified or the reason not.
No router, every model failing, or a secret in what would be sent is exit 3 and no attempt. A
diagnosis in no known shape is a failed attempt, never "nothing to do".

### install, init, status, doctor

`install` is described under [Install](#install). `doctor` and `status` are described under
[Configuration](#configuration).

`cmem-push init` sets another repo up. Run it in that repo:

```sh
cmem-push init                   # write the config and the three workflow files
cmem-push init --no-workflows    # the config only
cmem-push init --branches        # say which branch model the repo is in; writes nothing
```

- `.cmem-push.json` gets what was detected: the production branch (the remote's default branch)
  and the lint, test and e2e commands found in the Makefile, `package.json` or `pyproject.toml`.
  The base branch is left out so it stays detected: `staging` once `origin/staging` exists, the
  production branch until then. A command that was not found is left out too and listed, because
  an empty command in the file means "this repo has none".
- `.github/workflows/` gets `to-staging.yml`, `staging-to-production.yml` and `pr-check.yml`. They
  fetch cmem-push from the GitHub repo this copy was cloned from, at its production branch.
  `--tool-repo OWNER/NAME` and `--tool-ref REF` name another.
- A file that is already there is never overwritten. It is left as it is and reported as kept.
- `init` never commits and never creates a branch. In a repo with one long-lived branch,
  `--branches` prints the one command an admin would run to add `staging`.

Read what it wrote, then send it through a pull request. GitHub runs scheduled workflows from the
default branch only, so the two schedules start once the workflow files reach it.

A recipe is a ready config for one kind of repo, kept in `recipes/<name>/` with a `README.md` that
says what it assumes:

```sh
cmem-push init --recipe NAME     # copy the recipe's config instead of a detected one
```

- `init` on its own still writes the detected config, and lists the recipes whose `match` block
  fits the repo (its `owner/name` on GitHub, and files that must exist) with the command to use
  one.
- `--recipe` copies the config as it is. A repo that already has a different `.cmem-push.json`
  is left alone: the run exits 2 and writes nothing. An unknown name exits 2 and lists the names
  there are.
- After copying, `init` loads the config the way every command does. A recipe this version does
  not accept is removed again and the run exits 3.

`recipes/README.md` describes the files in a recipe folder and the `match` block.

`recipes/claude-mem/` is the recipe for Claude Mem and its forks. Its `README.md` lists what it
assumes, what each setting is for, the four read-only commands to check it against the real repo,
and its known limits. In a Claude Mem checkout:

```sh
cmem-push init --recipe claude-mem --no-workflows
```

Each command has a skill of the same name in `skills/`, and `install` links them into your agents.
A skill says which command to run, what it does, and what to do for each exit code, so an agent
can take the next step without asking anyone.

| Skill | Runs |
|---|---|
| `/cmem-push` | the whole path in order, stopping at the first gate that fails |
| `/cmem-pr` | `cmem-push pr` |
| `/cmem-review` | `cmem-push review` |
| `/cmem-stage` | `cmem-push stage` |
| `/cmem-preflight` | `cmem-push preflight` |
| `/cmem-promote` | `cmem-push promote` |
| `/cmem-triage` | `cmem-push triage` |
| `/cmem-resolve` | `cmem-push resolve` |
| `/cmem-eval` | `cmem-push eval review` |
| `/cmem-bench` | `cmem-push bench` |
| `/cmem-policy` | `cmem-push policy` |
| `/cmem-install` | `cmem-push install` |
| `/cmem-init` | `cmem-push init` |
| `/cmem-status` | `cmem-push status` |
| `/cmem-doctor` | `cmem-push doctor` |

`tests/unit/test_skills.py` checks every skill: its front matter, that it runs its own command,
that it says what exit codes 0 to 3 mean, and that a failed or blocked run names a next step.

### eval

```sh
cmem-push eval review                           # every reviewer, every case
cmem-push eval review --reviewers devin,codex --cases 'tenant-*' --limit 4
cmem-push eval review --jobs 4                  # ask four reviewers at the same time (default 3)
cmem-push eval review --resume                  # go on with the newest run
```

Before it starts, `eval` prints how many reviewer calls and JEV calls the run will make. Each reviewer
is then asked each case once. The results go to the ledger (`eval_runs`, `eval_results`) and are
printed one per line: caught, seen but not stopped, missed, false alarm, or the error.

- `eval` skips a reviewer that is signed out, out of credits or listed as out by the jury for the
  rest of the run. The output names it with the reason. It gets no result, so it never counts as a
  miss.
- A reviewer that timed out or gave no usable reply gets a result with the error. An error is never
  a pass.
- When JEV does not answer, or answers without a usable number, `eval` stores nothing for that
  reviewer answer. Three in a row end the run. Either way the command exits 3, because the
  measurement is not complete, and `--resume` asks those again.
- When an answer may not go to JEV at all, because it matches the secret pattern or is too long for
  JEV to read whole, `eval` stores it as that reviewer's error. Live `review` could not use such an
  answer either, and asking again would not change it.
- With no jury, no JEV or no reviewer that answered, the command exits 3. JEV is checked before the
  first reviewer is asked.

After the results comes a summary for each reviewer:

```text
devin (swe-2): answered 22/24 (92%), median 41.0s
  caught 11/15 of the defects it answered (73%), 11/16 of all defects (69%) with an error counted as a miss; seen, not stopped: 2
  evidence phrase in 12/15 (80%)
  JEV and the evidence phrases disagree on: boundary-pagination-off-by-one
  false alarms 1/7 (14%), noise 9
  median score 0.31 on defects, 0.86 on clean
tenant-scope: devin 2/2, cursor 1/2
codex: skipped, not measured (not signed in)
```

There are two catch rates. The first is over the defects the reviewer answered. The second is over all
defects and counts an error as a miss, so a reviewer cannot look good by failing on the hard cases.
`policy` reads the second. A rate with nothing under it prints as "none answered", never as zero. The
summary also counts the answers where JEV was close to a guess on whether the defect was named. With
`--json` the same numbers are under `summary`.

`--jobs N` asks up to N reviewers at the same time. One reviewer still gets one case at a time, so the
seconds measured for it are its own and not the length of its queue. A reviewer that turns out to be
signed out is asked once, not once per case.

`--resume` goes on with the newest run instead of starting one. It asks only the case and reviewer
pairs that have no result yet: the ones JEV could not judge, the ones a stopped run never reached, and
the reviewers that were skipped last time. A pair that already has a result is not asked again, even
when that result is a timeout, because the timeout is part of the measurement. The reviewers are the
ones the run started with unless `--reviewers` names others. Pass the same `--cases` and `--limit` as
the first time; a different number of cases, or a selection that leaves out a case the run already has
a result for, is refused with exit 2. The cost of every sitting is added up on the run; a sitting
that was killed before it could record its cost counts as none.

`eval` works from any folder and needs no repo. It never runs in CI. `eval triage` is not built yet
and exits 3. It will replay the `triage` command on closed pull requests.

The cases are small pull requests whose answer is known. `cmem_push.evalcases` reads them:

```python
from cmem_push import evalcases

cases = evalcases.select(evalcases.load(evalcases.folder(repo)), glob="tenant-*", limit=4)
```

A repo that has its own `evals/review/cases` folder uses it. Every other repo gets the 24 cases that
ship with CMEM PUSH. Each case is checked as it is read: the label, the severity, the answer key on a
defect case, an empty answer key on a clean case, and a diff in git format. A case that breaks a rule
stops the run with exit 2 and the name of the case. A case that matches the secret pattern is refused
the same way and is never sent to a model. A folder with no cases is exit 3, because nothing could be
measured.

`--cases` takes a glob over case ids. `--limit N` takes N of them: a defect, then a clean case, then
a defect again, so a short run still measures both kinds.

`cmem_push.evalscore` judges one reviewer's answer on one case:

```python
from cmem_push import evalscore, reviewing

review = reviewing.ask_review(run, ["devin"], reviewing.INSTRUCTIONS, evalscore.content(case), author)
scored = evalscore.judge(run, case, review)   # named, caught, evidence_match, false_alarm, noise, score
```

The reviewer is sent the title, the description and the diff, and nothing from the answer key. JEV
judges two things only:

- Whether a finding names the seeded defect. It is one call, and it is skipped when the review has no
  findings. On a `blocking` defect the catch counts only when the finding that names it is
  `[blocking]`. If the defect is named only as `[minor]`, the result is "seen, not stopped". When the
  review holds both labels, the same call also asks whether a `[blocking]` finding names the defect.
- The merge score, with the question `review` asks. A case has no CI, so the scorer is told the checks
  are taken as passing and the score moves with the findings.

Everything else is counted without a model. `evidence_match` says whether a finding holds one of the
case's evidence phrases. On a clean case, `false_alarm` is any `[blocking]` finding and `noise` is the
number of `[minor]` ones. On a `blocking` defect case, `false_alarm` means a `[blocking]` finding was
raised and none of them names the defect: the change would have been stopped for another reason.
`policy` needs that to tell which defects would have merged. When JEV gives no usable answer, `judge`
raises and the caller stores nothing for that answer.

### bench

```sh
cmem-push bench                # this repo's runs in the last 30 days
cmem-push bench --since 2w     # a number and h, d or w
```

`bench` reads the ledger and changes nothing. For each command it prints the runs, how they ended, and
the median and 90th-percentile seconds. For each step, named `command/step`, it prints how often the
step ran, how often it failed something, and the seconds it cost per failure it caught.

```text
acme/widget: 24 runs in the last 30d

commands
  pr          21 runs  ok 20  failed 1  blocked 0  median 69.0s  p90 77.0s
steps
  pr/e2e                  ran 20  failed 0  blocked 0  skipped 0  median 45.0s  caught nothing
  pr/test                 ran 21  failed 1  blocked 0  skipped 0  median 12.0s  258.0s per failure caught

flags
  never fires: pr/e2e ran 20 times, failed nothing, median 45.0s
not enough data: stage: 2 of 20 runs
```

The review section comes from the `reviews` and `findings` tables and the ledger rows of `review`:

```text
review (pass mark 0.80)
  9 PRs reviewed; rounds per PR: median 2, most 5
  heads to pass: 7 PRs passed, median 1, most 3; 2 not passed
  later rounds: 6 on 5 heads, 412.0s; raised a first blocking finding 1 time, changed the decision 2 times
  devin: answered 13, timed out 7 of 20 asks (35%), other errors 0, median 61.0s
  up to 10,000 bytes: 0 of 11 asks timed out (9 review runs)
  up to 35,000 bytes: 7 of 12 asks timed out (6 review runs)
  findings: 14 fixed, 3 dismissed, 2 open
  cost: JEV $0.0310 in 44 calls; reviewers not measured (their CLIs report no cost)
```

- Cost counts each dollar once. The JEV figure is what the review runs recorded. A `reviews` row's
  `cost` is that round's share of the same JEV spend, so it is not added again. It is counted from
  the row only when no run that recorded a cost holds that row, which is what a killed run leaves
  behind; the line then says how much came from rows (`jev_cost_from_rows`). The reviewer CLIs
  report no cost, so the JSON gives `reviewer_cost: null` and `reviewer_cost_measured: false`
  instead of a dollar figure.

- A head is one commit of a PR. It passed when a reviewer answered, no round on it raised a blocking
  finding that blocked, and its last round scored at or over `review.threshold`. As in `review`, a
  disputed finding (`dismissed`, note `disputed:`) does not block, here or in "later rounds".
  "Heads to pass" counts the commits a PR needed before one passed.
- "Later rounds" are rounds two and up on one head: how often one raised the head's first blocking
  finding, and how often the head's result after them differs from its result after round one.
- A reviewer's timeouts are its review rows whose error says so, or its entries in the `timed_out`
  list of the review runs, whichever count is larger.
- Timeouts by diff size need the size in the review run's ledger detail (`diff_bytes`, or `bytes`
  under `size`). Runs without it are counted on their own line. A run's answers are its review rows.
  When none is linked to the run, a run that reached a verdict counts one answer, which can only
  undercount the answers.

The flow section says how long a change takes to move:

```text
flow
  opened to staged: 12 PRs, median 4.0h, p90 22.5h
    PR opening times from GitHub
  staged to promoted: 9 PRs, median 15.0h, p90 23.0h; 3 staged and not promoted
  stage: 21 scheduled runs, 20 with nothing to do (95%); 1 run with no trigger recorded
```

- A PR is staged when the ledger has a `landed` record for it. It is promoted by the first `promote`
  run after that which ended ok, was not a dry run and did not say it had nothing to promote.
- The opening time comes from GitHub (`gh pr list`). When GitHub does not answer, or the repo has no
  GitHub origin, `bench` uses the ledger's first record of the PR and prints why. GitHub is not asked
  at all when no PR landed in the window.
- A run says how it was started in its ledger detail: `scheduled` is true for a run a schedule started
  (`CMEM_PUSH_SCHEDULED=1`, which the hourly run sets, or a GitHub schedule); every command records it.
  `nothing_to_do` is true when it found no work. Older runs without `scheduled` are counted as "no
  trigger recorded" and are left out of the share.

The escapes section lists merged PRs that look like they let a defect through:

```text
escapes (a heuristic: it reads commit subjects and changed files on origin/staging)
  2 of 31 merged PRs (6%): 1 reverted, 1 followed within 7 days by a fix to the same code
  PR #12 fixed 2.0 days later by 4be1c9a0 "fix: notes crash on empty body (#16)" (app/notes.py)
  PR #13 reverted 0.5 days later by 9d02aa17 "Revert "Add export (#13)"" (app/export.py)
```

It is a heuristic and says so every time. It reads the base branch as this checkout has it
(`origin/<base>`, else the local branch) and fetches nothing. A merged PR is a commit whose subject
ends in `(#N)` or starts with `Merge pull request #N`. It counts as reverted when a later commit names
it ("This reverts commit ...") or quotes its subject. It counts as fixed when a later commit within
`bench.escape_days` (7) has a subject that starts with `fix`, `hotfix` or `bugfix` and changes a code
file the PR changed. Markdown files and lockfiles are not counted as shared code, because nearly every
PR touches them. It cannot tell a fix for the PR from a fix that happens to touch the same file. When
the base branch is not in the checkout the section says "not read" and why, never "none".

`bench` raises a flag by rule and prints the numbers behind it:

- "runs too often": a command with 20 or more scheduled runs, of which more than 80 percent had
  nothing to do.
- "never fires": a step with 20 or more runs, no failures and a median over 30 seconds.
- "drop from the order": a reviewer asked 20 times or more that timed out more than 30 percent of the
  time.
- "duplicate work": a round answered more than once on one unchanged commit, with the seconds the
  repeats took.

`bench` lists a command, step, reviewer or schedule with fewer than 20 runs under "not enough data"
with the count it has, and raises no flag on it. Too little data is never printed as a clean result.
`bench` counts every step record it cannot read and says so in the output. A ledger it cannot read is
exit 3, and a `--since` value that is not a span is exit 2.

### policy

```sh
cmem-push policy
```

`policy` prints what the measurements recommend and the evidence behind each answer. It never edits
the config, never merges and never closes anything. It reads the ledger only and calls no reviewer, no JEV
and no GitHub.

```text
acme/widget: what the measurements recommend. Nothing is changed.

recommended order: devin, codex, grok
  2 of 3 reviewers ranked from eval results and live reviews: ...
  devin     utility 0.61  catch 14/16  false alarms 1/8  median 40.0s  errors 0/24 (0%)
  codex     utility 0.17  catch 10/16  false alarms 3/8  median 90.0s  errors 0/24 (0%)
  grok      not enough data: 6 of 16 cases

pass mark
  cut   unsafe passes  clean blocked
  0.70  8/36 (22%)     4/18 (22%)
  0.75  0/36 (0%)      4/18 (22%)  meets both limits
  recommended pass mark: 0.75, the lowest cut with unsafe passes at or under 10% and clean cases blocked at or under 25%
  configured pass mark 0.80: unsafe passes 0/36 (0%), clean blocked 4/18 (22%)

calibration (eval run 2, 48 scored answers; a case is safe when it is clean or a minor defect)
  raw cut  cases  safe  share safe, (safe + 1) / (cases + 2)
  0.05     48     16    0.34
  0.35     16     16    0.94
  0.95     0      0     -, no case
  ready to paste: "calibration": [[0.05, 0.34], [0.35, 0.94]]
  each point is rounded down and is no higher than the share at any higher cut that holds an unsafe case; a higher cut whose cases were all safe lowers nothing
  configured review.calibration: none, so the raw score is what is compared

recommended size limit: 20,000 bytes, the largest size at which at least 90% of the asks were answered
  stopped at up to 35,000 bytes: 10 of 14 asks answered (71%)
  configured: limits.diff_bytes 35,000, limits.piece_bytes 28,000

extra rounds (pass mark 0.80)
  round 2: pays: it changed the result on 4 of 20 heads (0 first blocking findings, 4 results turned around), 225.0s per change
  round 3: never pays: 16 heads reached it and it changed none, 960.0s spent

solvers: swe-2 verifies most often
  swe-2     12 of 16 resolutions verified (75%)
  opus      not enough data: 1 of 16 attempts (1 verified)
```

- Pass mark. The table covers every cut from 0.05 to 0.95 (the measured separation between defects
  and correct changes sits under 0.50) on the newest eval answers of all reviewers. An unsafe pass is a `blocking` defect case that would have merged: a score at or over the
  cut and no blocking finding. A clean case is blocked by a blocking finding or by a score under the
  cut. The recommendation is the lowest cut whose unsafe-pass share is at or under
  `policy.max_unsafe_pass` (0.10) and whose clean-blocked share is at or under
  `policy.max_clean_blocked` (0.25). When no cut meets both, it says so and recommends none. It needs
  `policy.min_cases` (16) scored answers of each kind. With `review.calibration` set, the configured
  pass mark is held against the probability, as `review` holds it.
- Calibration. From the scored answers of the newest `review` eval run, for every raw cut from 0.05
  to 0.95: how many cases scored at or over it, how many of those were safe to merge (labelled clean,
  or a defect of severity minor), and the smoothed share (safe + 1) / (cases + 2). A cut with no case
  shows no share. The ready-to-paste `review.calibration` is built from the rows where the share
  rises, each point rounded down. A point is lowered to the share at any higher cut that holds an
  unsafe case, so no point says more than the scores above it show. A higher cut whose cases were
  all safe lowers nothing: its share is smaller only because it has fewer cases, and without this a
  handful of safe cases at the top would keep every point under the pass mark. The list always
  passes the config check. It needs
  `policy.min_cases` (16) safe answers and 16 unsafe ones. With fewer of either it prints the table and
  recommends none, because a run with no unsafe case would show every score as safe.
- Size limit. It uses the same size bands as `bench`, from this repo's review runs. A band with
  fewer than 5 asks is not judged. The recommendation is the largest band, going up from the smallest,
  in which at least 9 asks in 10 were answered. If even the largest diffs were answered, it says no
  limit was seen and recommends none.
- Extra rounds. For round two, round three and so on, from this repo's reviews: how many heads
  reached the round and on how many it changed the result, by raising the head's first blocking
  finding or by turning the head's result around. A round "pays" when it changed a result at least
  once, and the line gives the seconds it cost per change. It "never pays" when `policy.min_cases`
  heads or more reached it and it changed none.
- Solvers. For each solver model in the `resolutions` table: attempts and how many verified. The
  one that verifies most often is named, among the solvers with `policy.min_cases` attempts.
- Too little data. Each answer then reads "not enough data" with the count it has and the count
  it needs, and recommends nothing.

The reviewer order comes from `policy.rank`, which `review` also asks:

```python
from cmem_push import policy

ranking = policy.rank(config, ledger, ["devin", "codex", "cursor"], change)
if ranking is not None:
    reviewers = ranking.order      # best first; ranking.basis and ranking.detail say why
```

`rank` reads the eval results and the live reviews in the ledger and gives each reviewer a utility:

```text
utility = catch rate - false_alarm_weight x false-alarm rate - seconds_weight x median seconds / 200
```

- Only the newest answer for each case and reviewer counts, so a new `eval` run replaces the old one.
- The catch rate is over every defect case the reviewer was asked. An error counts as a miss, so a
  reviewer cannot look good by failing on the hard cases. The false-alarm rate is over the clean cases
  it answered. Both are smoothed as (hits + 1) / (cases + 2).
- Median seconds and the error rate use the eval answers and the live reviews together.
- A reviewer needs `policy.min_cases` (16) cases to be ranked, with at least one defect case and one
  answered clean case. A rate with no case under it is `null`, not 0.5, and the reviewer is `not enough
  data`. One whose error rate is over `policy.max_error_rate` (0.30) is not ranked.

`rank` returns `None` when fewer than two of the reviewers can be ranked, and the caller keeps the
order it had. Otherwise `order` holds every reviewer it was given: the ranked ones by utility, then the
ones with too little data in the order they came, then the ones over the error limit. No reviewer is
dropped, so `review` never ends up with fewer reviewers than it started with. `detail` gives each
reviewer's numbers and its status: `ranked`, `not enough data` (with the cases it has and the cases it
needs, and in `why` what is short) or `error rate over the limit`.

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
- `commands.proof`, when set, must hold `{files}`, the place for the test files it runs. It is used by
  the red-first proof of `pr` and by the proof of a blocking finding in `review`.
- `stage.test_parts` is 1 or more. Above 1, `commands.test_split` must hold `{part}` and `{parts}`:
  the trial merge runs the test command in that many parts at once.
- `review.lesson_projects` is a list of claude-mem project names (see "Past lessons"). Left out, it is
  this repo's own name; `[]` asks claude-mem nothing.
- `review.lanes`, 1 or more, is how many pieces of a big diff are reviewed and proven at once. Proofs
  then run your test command in several work trees at once: a suite that cannot run twice side by side
  (a fixed port, one shared database) wants 1.
- `triage.verdicts` maps a name to `{"means", "next"}`, with `next` one of `land`, `finish`, `close`,
  `hold` or `block`. Left empty, the five defaults apply: `MERGE`, `REWORK`, `SUPERSEDED`, `DECLINE`
  and `HOLD`. `triage.protected_verdict` must be one of the names.
- `database.version` needs both `file` and `pattern`, and the pattern has one group around the number.
- `promote.tag` must produce a tag name git accepts; `""` means no tag. When git cannot run to check a
  tag or branch name, the command is blocked (exit 3): that says nothing about the setting.
- `promote.overlap_ignore` is a list of globs, each naming a file; `[]` makes every shared file count.
- `promote.hold_on` is `any` or `serious`: which confirmed findings of the combined review hold a release.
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

### Progress while a command runs

A long command says where it is on stderr, one line at a time, with the clock time in front, so a log
shows how long each wait was:

```
2026-12-16T09:14:03+00:00 step review
2026-12-16T09:14:03+00:00 asking cursor: piece 3 of 101
2026-12-16T09:31:40+00:00 proving blocking finding 1 of 2
2026-12-16T09:31:40+00:00 proof: asking a model to write a test
2026-12-16T09:42:15+00:00 step review: failed in 1692.4s
```

A line is printed when a step starts and ends (with its seconds and outcome), when a reviewer is asked,
when a blocking finding is put to the proof, and when a configured command runs outside a step (the
proof's setup and test runs, the base test run, the trial merge's and resolve's commands). Lines hold
names, counts and numbers only: never text from a model, a pull request, a finding or a file. stdout is
not touched, so with `--json` it is still one JSON object. In the hourly run these lines land once in
the schedule's log, beside the run's own lines, which use the same clock time.

## Schedules

| File | When | Runs |
|---|---|---|
| `.github/workflows/ci.yml` | every pull request, pushes to `staging` and `main`, and when `stage` starts it | the tests and the type check |
| `.github/workflows/to-staging.yml` | hourly at minute 23, and on demand | `cmem-push stage` |
| `.github/workflows/staging-to-production.yml` | every 24 hours at 05:47 UTC, and on demand by an admin | `cmem-push promote` |

Scheduled workflows run from `main`, so the two schedules start once these files reach production.
GitHub can fail to start a new schedule without saying so. After a first promotion, look for a run marked
"scheduled" in the Actions tab within a few hours. Until there is one, start the workflow by hand there.
A run of `staging-to-production.yml` started by hand passes `--manual`. Neither workflow calls a
model.

`templates/workflows/` holds the same two files for another repo, and `pr-check.yml`, which runs
`cmem-push pr --check` on every pull request. `cmem-push init` copies all three. The first two set up Node,
which `stage` and `promote` need. A repo that copied them before this has to add that `setup-node` step, or
its runner needs a Node that is new enough already.

The ledger survives between runs. Each run restores the newest saved ledger from the Actions cache
before it starts and saves its own at the end, also when the run failed, so `promote` sees an
unfinished deploy or an incident an earlier `stage` or `promote` run recorded. Both workflows share
the `cmem-push-ledger-` cache key prefix. When no saved ledger is found (the first run, or a cache
GitHub evicted after 7 days unused) the run goes on and warns that the ledger started empty, in its
log and its summary, so nobody reads its result as "no earlier failures". When the restore step
itself fails, the job stops before `stage` or `promote` runs and saves no ledger: a run without the
earlier ledger could promote past an open incident, and the empty ledger it saved would be the one
every later run restores. The restore step can also report a failed download as "not found", so a run
that found nothing asks GitHub whether a ledger is saved, and stops the same way when there is one or
GitHub does not answer. Re-run the failed job.

GitHub's save step only warns when its upload fails. So each run then looks its own saved ledger up,
and ends red when it is not there, also when `stage` or `promote` itself went well: the next run would
start from an older ledger. What the command did still stands, and its own step shows how it went.

GitHub lists each scheduled run as a check on the commit `main` is at. It says how the run went, not
whether the code is good, so `stage` and `promote` leave it out: a failed run does not hold the next
one, and a commit with no other check has no checks and is refused. They leave out only a GitHub
Actions job whose run is of `to-staging.yml` or `staging-to-production.yml` and was started by the
schedule or by hand. A pull request can start neither, and a run it did start always counts. Rename
one of the two files and its runs count again.

The two workflows share one concurrency group, `cmem-push-ledger`, so they never run at the same
time in one repo. Without it, both could restore the same ledger, and whichever saved last would drop
the other's rows, an open incident or an unfinished deploy among them. A run that starts while the
other is going waits for it and is never cancelled. GitHub keeps at most one waiting run per group,
which is enough for an hourly and a daily job that each stop within the hour; a run started by hand
while another waits takes the waiting one's place. `to-staging.yml` stops after 50 minutes: `stage`
runs the test command once for each ready pull request that is behind staging. This repo splits
that suite into 4 parts that run at once (`stage.test_parts` and `commands.test_split`), the same
split CI uses, so one trial takes about as long as CI's longest part. A run cut off there leaves
what landed in place, and the next one goes on.

When a promote run in CI has the variable named by
`database.production_url_env` set, the backup it makes goes under `CMEM_PUSH_HOME`, which in CI is the
cached folder, so the backup lives in the Actions cache and can be evicted with it: keep a copy
elsewhere if the backup matters.

GitHub [starts no workflow](https://docs.github.com/en/actions/concepts/security/github_token) for a
merge made with a workflow's own token, except one started by `workflow_dispatch`, and `promote`
refuses a commit that has no checks. So set `stage.ci_workflow` to the file name of your CI workflow
(here `ci.yml`) and give that workflow a `workflow_dispatch` trigger, also on the default branch. When
the base tip has no run of it, `stage` starts one, which is why `to-staging.yml` has `actions: write`.
A start GitHub refuses ends the run red (exit 3) and the next run tries again. GitHub starts it on the
branch, not on a commit, so `stage` says CI started on a commit only when it sees the run there. If
staging moved first, it names the commit that has the run, and the next run looks at the new tip. When the setting is
empty, `stage` says so after a landing and starts nothing. If your CI cancels older runs, put
`github.event_name` in its concurrency group, or a started run could cancel a push's own.

A workflow's token cannot be given the right to change workflow files: the
[`permissions` key](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)
has no such entry. GitHub can refuse to merge a pull request that edits `.github/workflows/`. `stage`
then skips it, names that as the reason, and lands the rest; a person merges it. GitHub's docs do not
say when a merge or the push `promote` makes is refused, so a promotion that changes workflow files
may need an admin to run `cmem-push promote --manual` on their own machine.

A repo secret named `CMEM_PUSH_TOKEN` avoids both limits: a token that may write contents, pull
requests, commit statuses and workflows, and read checks and actions. The workflows use it when it is
set and the workflow token when it is not.
All three templates also fetch cmem-push itself with it, so the tool's repo can be private;
`pr-check.yml` still sets `cmem-push/size` with the workflow's own token. GitHub gives a pull request
from a fork no secrets, so with a private tool repo the check on a fork's pull request cannot fetch
the tool and fails.

### The hourly review

CI never calls a model, so reviews run on a person's machine, on a schedule that
[`cmem-push install --schedule`](#review-every-hour) turns on. `python -P -m cmem_push.hourly --repo
PATH --slug owner/name` is one unattended run for one repo:

1. `cmem-push resolve --pr N --push` for each open PR into the base branch that `resolve --all --own`
   would take (a branch of this repo that is not a person's draft) and that cannot land as it is: it conflicts with the base, has open
   blocking findings or a triage gap list, or carries generated files. A contributor's branch is left
   to you. After an hour no further PR is started on.
2. `cmem-push review --all`, which reviews every open PR that has no status on its head.

A run with nobody watching must not go round in circles or spend twice on the same work:

- One run per repo at a time. A run that starts while the last one, or a command it started, is still
  going exits at once. The lock holds the owner's process id, and one left by a dead process is
  taken over.
- `resolve` gets one turn per head commit. If it did not work, or ran out of time (2 hours), the PR
  waits for a new commit. You can still run `cmem-push resolve --pr N --push` yourself.
- Without write access to the repo nothing runs and the exit code is 3. A review that may not set a
  status would be done again, and paid for again, every hour.
- The LLM Jury's own Stop hook is off (`LLMJURY_CROSS_REVIEW=off`) in what the run starts. With it on,
  every answer from a model that works on a PR would set off another review.

A review is stopped after 6 hours, and the next run goes on with the PRs that have no status yet. A
command that is stopped is told first, with the signal Ctrl-C sends, and has 30 seconds to stop its
models and record the run before it is killed. That holds when the run itself was started in the
background (`nohup`, a shell's `&`), where Ctrl-C is ignored: the commands it starts still hear it.
The exit code is the worst of what ran. Everything it starts has `CMEM_PUSH_SCHEDULED=1` set.

## Path rules

`cmem_push/paths.py` decides which changed files a rule is about. `pr` uses it through the diff
gates; `review`, `stage`, `triage` and `resolve` use it too.

- Globs start at the repo root. `*` and `?` stay inside one folder name, `**` is any number of
  folders, and `dist/` or `dist/**` is everything under `dist`. `README.md` means the one at the
  root; write `**/README.md` for all of them. A changed file may be given as `src/a.py`, `./src/a.py`
  or `/src/a.py`: all three are the same file.
- `paths.groups(names, generated, forbidden, protected, flagged)` says which changed files fall under
  which `paths` rule, with each rule's `why` (and `owners` for protected files).
- `readme_gate`, `forbidden_gate` and `protected_gate` each return a list of failures in plain words
  that name the rule, or an empty list when the change passes.

## Diff checks and size

Also in `cmem_push/paths.py`, for the size gate and the `gates.patterns` rules:

- `paths.diff(repo, base, head)` is the diff byte for byte, the same whatever your own git settings
  say. It needs git 2.41 or newer and stops with exit 3 on an older one.
- `paths.added_lines(diff)` lists every added line with its file and line number, and
  `paths.pattern_hits(diff, patterns)` reports each added line a `gates.patterns` regex does not
  allow. Removed and unchanged lines never count. A pattern that matches an empty line is a config
  error (exit 2), because it would flag every added line.
- `paths.measure(repo, base, head, exclude)` gives the bytes and file count of the diff a reviewer
  reads, and `size_gate` compares them with `limits.diff_bytes` and `limits.files`. Pass the merge
  base as `base` to measure a branch the way its pull request shows it.

Left out of the size, each with its reason in the result: files matching an `exclude` glob, binary
files, files the base branch marks `linguist-generated` in `.gitattributes`, and the lockfiles below.
The base branch's `.gitattributes` decides what is generated or binary, so a change cannot shrink
itself by marking its own files. Your personal attributes file is not read; the repo's own
`.git/info/attributes` still is. The lockfiles, in any folder: `package-lock.json`,
`npm-shrinkwrap.json`, `yarn.lock`, `pnpm-lock.yaml`, `bun.lock`, `bun.lockb`, `deno.lock`,
`Cargo.lock`, `poetry.lock`, `uv.lock`, `Pipfile.lock`, `pdm.lock`, `Gemfile.lock`, `composer.lock`,
`go.sum`, `flake.lock`, `mix.lock`, `pubspec.lock`, `Podfile.lock`, `Package.resolved`,
`packages.lock.json` and `gradle.lockfile`.

`cmem_push/gates.py` puts those checks together for `pr`. `gates.read(cfg, repo, base, head)` reads a
change once and `gates.run(cfg, change, author)` checks it against every gate below. Nothing stops at
the first failure, so one run shows everything that is wrong. Every failure names its rule.

| Gate | Fails when | Setting |
|---|---|---|
| `size` | The diff is over the byte or file limit. | `limits.diff_bytes`, `limits.files` |
| `paths` | The change touches built output or a file no pull request may change. | `paths.generated`, `paths.forbidden` |
| `readme` | The change does not touch the `README.md` at the repo root. | `gates.readme` |
| `patterns` | An added line matches one of the repo's own patterns. | `gates.patterns` |
| `secrets` | An added line looks like a key or token. The line is named, never shown. | none |
| `debug` | An added line is debug residue. | `gates.debug` (`false` switches it off) |

Debug residue is a statement left over from looking at a problem: `breakpoint()` or a `pdb` import in
Python, `debugger;` or a focused test (`it.only(`, `describe.only(`, `fit(`) in JavaScript and
TypeScript, `binding.pry` or `byebug` in Ruby, `dbg!(` in Rust, and a merge conflict marker in any
file. Each rule reads only files of its own language and wants the statement itself, so a README
that mentions `breakpoint()` passes.

Three things are reported without failing the change. A file under `paths.protected` that the author
does not own is a warning, because an owner can still approve the pull request and `stage` checks
that. Files under `paths.flagged` are listed with the reason they need a judgement. A key or token
in a line the change removes or leaves alone is a warning to rotate it: the change cannot take it
out of the history, and `review` will not send that diff to a model.

## Splitting a big change

`cmem_push/pieces.py` works out how to split a change that is over the size limit into a stack of
smaller pull requests, and `cmem_push/splitting.py` puts its steps together for `pr`.

`cmem-push pr` does this on its own when the size gate is the only gate that failed. It first proves
the whole change, then plans the parts, proves each one, pushes `<branch>-part-1`,
`<branch>-part-2` and so on, and opens them as a stack: part 1 into the base, each later part into
the part before it, as a draft. Your own branch is not pushed. If it already has an open pull
request, that one gets a comment listing the parts when a part is first opened; later runs, which
only update the parts, do not comment again. `pr --no-split` fails the change on its size instead
(exit code 1).

Each part's description says which part it is, lists its files and shows the commands as they ran
on that part. The red-first proof is shown on the last part, which is the whole change. A part that
is still over the limit, because it is one unit or because parts had to be joined, says that review
will take it in pieces. If the whole change passes but no smaller part passes on its own, the
change is opened as one pull request over the limit, with a warning that gives its size and the
limits; `pr --check` sets `cmem-push/size` to failure on it, so it cannot land unnoticed. Run `pr` again after a fix and the parts are updated in place; a part left on
origin by an earlier, longer split is named in a warning so you can close it.

Each part carries its own piece of your `README.md` change, because the `readme` gate holds for every
pull request. `cmem_push/readme.py` cuts the change into paragraphs (and into list items and table
rows when there are fewer paragraphs than parts) and gives each to the part whose files it names. A
table's header, its line of dashes and its first row always go to one part together. The
last part ends with exactly your README. Nothing is written for you: when there is too little to go
round, the parts left without one are named in a warning, and so is any part that fails another diff
gate on its own, because `pr --check` will fail on it.

When a part lands, bring your branch up to date (`git merge origin/<base>`) and run `pr` again. It
asks GitHub which parts were merged into the base (`cmem_push/landed.py`) and goes on with the rest
under the numbers they had: the next part is moved to the base and taken out of draft, unless you
give `--draft`. Until your branch holds what landed, `pr` stops before any test (exit code 3) and
says so. `README.md` may conflict in that merge, because the part that landed holds some of your
README change; your side already has those words. You do not have to: `stage` moves the next part to
the base when it lands a part, and marks it ready and lands it in the same run once its checks and its
review are green (see "Our own drafts" under `stage`).

`splitting.plan(cfg, repo, change)` returns the parts, in the order they would be opened:

1. Files that must travel together become one unit: a source file with its tests, every file
   matching one `split.pairs` entry, and both names of a renamed file.
2. A unit comes after the units it imports from. Units that import each other become one unit,
   because they only pass their tests together.
3. When the order cannot be read from the files (a language whose imports are not read, a file that
   does not parse), the model router is asked once, read-only, to propose one. The proposal only
   decides what the imports left open, and each part still has to prove itself. No router, or an
   answer that is not an order, changes nothing: the computed order is kept and the plan says so.
4. Units fill parts up to `limits.diff_bytes` and `limits.files`, with some room kept for the part's
   piece of the README change. A unit over the limit on its own is its own part and is flagged.
5. A part that adds production code and no test is joined to the part after it, because it could
   prove nothing on its own. `--no-tests-reason` switches this rule off.

`splitting.build(...)` turns the plan into commits, one per part, named `<branch>-part-1`,
`<branch>-part-2` and so on. Part 2's commit holds the base plus parts 1 and 2, so the last part
holds exactly your change. The commits are made without touching the folder you work in.

Every part but the last is checked out into a clean folder and must pass `setup`, `lint`,
`typecheck` and `test` there (the last part is the whole change, which `pr` has already run). A
part that fails is joined to the next one and tried again, and the plan says which and why. A part
that cannot be checked, because a command timed out or could not start, stops the split with exit
code 3. `e2e` runs on the whole change only.

Running it again is safe. A part that origin already has and that did not change keeps its commit.
A part that changed gets a new commit on top of the old one, so pushing it never needs a force.
A commit someone made straight on a part branch is never dropped: if your branch does not hold
its change, the build stops before any part is tested (exit code 3) and prints the `git cherry-pick`
command that brings it in. It also stops when a part branch holds newer commits of the base than
your branch does (someone pressed "Update branch" on the part), because building on it from older
files would undo those commits. Merge the base into your branch and run `pr` again.

The pieces it is built from:

- `pieces.units(names, pairs)` groups files that must travel together: a source file with its tests
  by name (`foo.py` with `test_foo.py`, `foo.ts` with `foo.test.ts` or `foo.spec.ts`, `conn.go` with
  `conn_test.go`, `JSON.java` with `JSONTest.java`) and every file that matches one `split.pairs` entry, which is a list of globs.
- `pieces.order(units, read_file)` puts a unit after the units it imports from, reading Python and
  JavaScript or TypeScript imports. Units that import each other are merged into one unit, because
  they only pass their tests together. On a file it cannot parse, an import that could mean two
  changed files, or code in a language it does not read (Go, Rust, Java and the like, by file
  ending), it keeps the order given for those units and says why, so the caller knows the order is
  a guess. Docs, data, styles and SQL are taken to import nothing. A Python test also waits for
  each changed `conftest.py` above it. The reading is a heuristic, so `pr` will still run each
  part's tests before it opens anything.
- `pieces.pack(units, sizes, limit_bytes, limit_files)` fills parts in order. A unit that is over
  the limit on its own becomes its own part and is flagged.

## Reviewing a big diff in pieces

Also in `cmem_push/pieces.py`, for a diff too big for one reviewer to take whole. `review` uses it
for a contributor's PR over `limits.diff_bytes`, and for any diff no reviewer answered on whole: each
piece is reviewed and scored on its own and the PR's score is the lowest (see **Pieces** under
`review`). A PR of ours over the limit goes to `pr --split` and its parts are reviewed.

- `pieces.cut(diff, limit_bytes, pairs)` splits one diff into review pieces. A file stays with its
  tests when the two fit, a file is cut only between hunks and only when it alone is over the
  limit, and every byte of the diff lands in exactly one piece. A piece that could not be made
  small enough says so.
- `pieces.file_map(names, read_first_line)` is the one line per changed file (its docstring or first
  comment, else its path) that goes with every piece, so a reviewer knows what the other pieces hold.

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
             "trusted_reviewers": [], "reviewers": {}, "calibration": []},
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
`review.threshold` must be above 0 and at most 1, `review.calibration` must be `[raw score,
probability]` pairs as described under Rounds, and `review.max_rounds`, `limits.diff_bytes` and
`limits.files` must be 1 or more. `trusted_reviewers` and `data_checks` are lists of names, with no
empty entries. Keys `cmem-push` does not know are kept as they are, except a name a Python
dictionary already uses (`items`, `keys`, `get` and the like), which is refused. A config or build
file that is a link pointing nowhere is an error, not a missing file.

The environment settings are named in `.env.example` (names only). A test fails when a setting
written out in the source is missing from it, when a `CMEM_PUSH_*` name in it is missing from the
environment table in `AGENTS.md`, which says what each one does, or when a setting in
`config.DEFAULTS` is missing from the config block here or from the one in `AGENTS.md` (both must
list it). These environment variables change where things live:

| Variable | Default | Purpose |
|---|---|---|
| `CMEM_PUSH_HOME` | `~/.cmem-push` | Ledgers and channel checkouts |
| `CMEM_PUSH_CHANNEL` | `dev` from a checkout, else the installed channel | `dev`, `staging` or `production` |
| `CMEM_PUSH_GH` | `gh` | GitHub CLI binary |
| `CMEM_PUSH_NODE` | `node` | Node, which runs the TypeScript decision |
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
not signed in, or a command file cannot load. `node` is listed too: `stage`, `promote` and `triage` need it (22.18 or
newer in the 22 line, or 23.6 and later) and the other commands do not. Each tool it asks gets 30 seconds; one that hangs is
reported as a failed call.

`cmem-push status` reads the ledger back: recent runs in this repo, how long PRs took to open (only
`pr` runs that ended ok count), the last `stage` and `promote`, and the parked PRs, which it asks
GitHub for (see `stage`).

The tools `cmem-push` starts (`git`, `gh` and your own lint, test and deploy commands) run
without a terminal. They cannot stop to ask for a password, so sign in first (`gh auth login`, an
SSH agent or a credential helper). When one runs out of time, it and everything it started is
stopped. A command is done when it exits: a process it leaves running in the background, such as a
server started by a deploy script, is not waited for.

### This repo's own settings

`cmem-push` runs on itself with the `.cmem-push.json` at the root. Seven of its settings need a
word:

- `promote.hold_on` is `serious`, because this repo's own releases were held by findings such as a line in
  this README that was out of date. The owner approved the rule on 16 December 2026.
- `stage.ci_account` is `github-actions[bot]`, so the daily promotion trusts the staging status the
  hourly workflow sets. It is trusted for CI's own statuses only, never for a review.
- `review.calibration` is `[[0.05, 0.8], [0.65, 0.81], [0.75, 0.85]]`. It comes from 80 reviewer
  answers on 42 changes merged into another project, by the rule `policy` uses: of the 40 answers
  that scored 0.05 or more, 36 were safe to merge (clean, or a minor defect), and the points are
  capped by the higher cuts that held an unsafe case. The numbers are in the note on pull request
  #2. With it, a raw score of 0.05 or more is compared as a probability of 0.80 or more and passes
  the 0.80 mark; a lower one gets another review. A blocking finding that was reproduced still
  fails the review at any score.
- `commands.failures` is `^FAILED (.+?)(?: - .*)?$`, the test name in each `FAILED` line pytest
  prints. A proof confirms a finding only when a test fails by name, so a model's test file pytest
  cannot collect (an `ERROR` line) leaves the finding `unproven`.
- `review.lanes` is 6. The combined review of this repo cut 2.4 MB into 102 pieces and took 2 hours
  47 minutes one piece at a time. A proof here runs only the test files it added (`commands.proof`), in
  its own work tree, so proofs can run side by side.
- `review.lesson_projects` is `["claude-mem", "cmem-push"]`: the project this tool was built for, and its own.
- `commands.test` is `python3 -m pytest -q`, the whole suite with the end-to-end tests, and
  `commands.e2e` is `""`. An `e2e` command would run the end-to-end tests twice on every `pr`. They
  stay in `test` because the trial merge in `stage`, the proof's fallback and `resolve` run `test`
  alone.
- `stage.test_parts` is 4 and `commands.test_split` is `python3 tests/ci_parts.py {part} {parts}`,
  the same split CI uses. A trial merge of this repo runs those four parts at once.
- `commands.typecheck` installs the pinned TypeScript without running any package's scripts, then
  checks the types. It installs each time because every check runs in a clean work tree.

## JEV decisions

`src/cmem_push/jev.py` is how a command asks JEV a bounded question, such as which reviewer fits a
change or whether a pull request is safe to merge. It starts the launcher named by `CMEM_PUSH_JEV`
(default `~/.local/bin/jev-mcp`), waits for its handshake, sends one request over stdio and reads the
answer. A JEV that refuses the handshake is never sent the request.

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
- `{"op": "ask", "peer", "author", "instructions", "content", "limit"}` asks one reviewer. The answer
  is the review, or `ok: false` with the kind and the reason: `outage` (not asked), `no_answer` or
  `bad_answer`.
- `limit` (seconds, optional) is how long the reviewer may take. The jury starts each reviewer's CLI
  through its own `run(..., timeout=...)`, with 70 seconds for Cursor and Grok and 150 for Devin.
  When the jury has that `run`, the bridge gives every call of 60 seconds or more (a model call; the
  jury's git helpers use 5 to 20) the caller's limit when it is longer. It never lowers a limit and
  changes nothing else. The answer's `time_limit` is `caller` when the jury's `run` was wrapped this
  way and `jury` when it was not (no `limit` sent, or no such `run`). With a caller's limit shorter
  than the jury's it is still `caller`: nothing is raised inside, and the caller ends the process
  at its own limit. Codex and Claude run through the
  jury's own delegator classes, so their limits are not changed. A `limit` that is not a number
  above 0 is a bad request.
- It uses four functions from the jury: `ask_peer`, `chain`, `model_for` and `outages`. If one is
  missing it exits 3 before it asks anything, so a jury update cannot turn into a wrong answer.
- One process asks one reviewer. Whatever the jury or a reviewer's CLI prints goes to stderr.
- `run` is optional. Exit codes: 0 the bridge worked, 2 a bad request, 3 for either request when
  the jury could not be loaded or lacks one of the four functions, and for `reviewers` when the jury failed while
  listing. A fault inside the jury while one reviewer is asked is `no_answer` from that reviewer
  (exit 0), and nobody is asked when the outage list cannot be read. Every exit prints one JSON line.
- A review counts only in the known shape: `approve` with no findings, or `changes_requested`
  with findings that each say something. Anything else is `bad_answer`, and the next reviewer is
  asked. `jury.py` checks the same shape again: a malformed review the bridge passed on as good is a
  broken bridge, so the run stops (exit 3).

Tests use `tests/fakes/jury_module.py`, a stand-in jury, through the `fake_jury` fixture in
`tests/fakes/model_fakes.py`.

## Reviewers

`src/cmem_push/jury.py` is what a command calls to get a review. It never imports the jury. It runs
the bridge above under `CMEM_PUSH_JURY_PYTHON`, one process per reviewer. It sends a limit of 200
seconds, which the bridge gives the jury's reviewer calls, and stops the process 15 seconds after
that if it is still running, so the reviewer's own timeout comes back as a normal answer first.
When the jury's own shorter limits applied, the run's notes say so once, and the notes reach the PR
comment and the ledger.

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
- It runs with `LLMJURY_CROSS_REVIEW=off`, so a `resolve` you start by hand does not set off the LLM
  Jury's own Stop hook on every answer a model gives.
- `ok` is true when a model served the task, and `model` names it. When every model failed, `ok`
  is false and `reason` lists each one with why. The caller treats that as blocked.
- `output` is the start of the model's reply. The router keeps only the first 400 characters, so
  ask the model to write anything longer into a file in the folder.
- A router that runs past `timeout` (one hour by default), prints no result, or prints one that
  does not agree with its exit code or has a field of the wrong type raises `RouterError`. Nothing
  is retried here.
- A task that matches a secret pattern is never sent.

Tests use `tests/fakes/router`, a stand-in router, through the `fake_router` fixture. Like the real
one, it takes `run --host H --cwd DIR [--read-only] [--escalate]` and refuses any other command or
flag. `tests/fakes/proving_router` writes nothing when it is asked for a read-only run.

## Development

### How big a pull request may be

A pull request is split only when its size would break review. `.github/pr-guard.env` holds this
repo's limits for the push guard: 75,000 bytes of diff and 50 files. `.cmem-push.json` sets the same
`limits` for the tool, and a test keeps the two equal. The byte budget comes from a
size test on 2026-12-15, in which both reviewers still answered on changes of 60 KB and 77 KB. One
reviewer gave no answer once at 49 KB, so a change no reviewer answers on is still cut smaller and
tried again. The guard reads the file from the branch a pull request targets, so a change cannot
raise its own limit.


Python 3.11 or newer, with no packages at runtime. To develop, install `pytest`, the pinned `typescript`
and Node.

The decision whether a commit or pull request may move on, whether a triage opinion settles the
verdict, and which findings hold a release, is written in TypeScript (`src/cmem_push/decide/`). Reviews kept finding wrong states in the code that decides what merges, and
types can make such a state impossible to write: a refusal without a reason does not compile, and neither
does a status that counts without a check of who set it, or a verdict that lands a pull request and lists what
must change first. `tests/types/wrong.mts` holds one such line for
each rule. Node runs the files as they are, which takes 22.18 or newer in the 22 line, or 23.6 and later.
Python still reads GitHub, git and the ledger. It sends the facts of all open pull requests to one Node
process. A start takes 0.1 to 0.2 seconds, and a `stage` run needs two to four. `triage` starts one for each pull
request it asks models about, and keeps it open for all its reviewers. No Node, an old one, or an answer in another shape is exit 3, never a yes.

```sh
python3 -m pip install pytest
python3 -m pytest -q                 # everything
python3 -m pytest -q tests/e2e       # only the end-to-end tests
npm ci --ignore-scripts && npx --no-install tsc   # the type check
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
  was run. `commits=<git repo>` makes a rule refuse a commit that repo does not have, as GitHub does.
  Like the real `gh`, `pr view` and `pr list` print only the `--json` fields that were asked for, and
  `pr list` keeps only the pull requests whose `--head`, `--base` and `--state` match. The rules are
  data; a test writes a rule and does not edit `tests/fakes/gh`.
- `run_cli`: runs the real CLI in a subprocess and returns `(code, stdout, stderr)`.

The schedule tests use `timers` from `tests/fakes/timer_fakes.py`, stand-ins for `launchctl` and
`systemctl`. Like the real ones, they refuse a command they do not have and find only your own jobs
(`gui/<uid>`, `--user`), so a test cannot pass when the tool asked for the wrong thing.

To add a command, add one file to `src/cmem_push/commands/` with a `register(subparsers)` function.
The CLI finds it, gives it `--repo` and `--json`, and records its run in the ledger.
Any other new module needs its own entry in the layout in `AGENTS.md`. A test checks that, and a mention
in another module's description does not count.

The ledger schema changes only through a new numbered file in `src/cmem_push/migrations/`. A
migration that already ran is never edited, and one that holds its own `COMMIT` is refused.

Commands reach git and GitHub only through the wrappers in `src/cmem_push/`, and those refuse what a
gate should never do by accident:

- A ref, remote, path or PR reference that starts with `-` is refused. A branch can be named
  `--output=x`, and git or `gh` would read it as an option.
- A git that could not run, or failed, is exit 3. It is never read as "the file is not there", "no such
  commit" or "no origin": `gitio.has_path` and `gitio.read_file` say what a commit holds, and raise when
  git could not look.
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

CI (`.github/workflows/ci.yml`) runs on GitHub-hosted runners only (this repo skips self-hosted CI). It
runs the tests on Python 3.11 and 3.14, on every pull request and on
pushes to `staging` and `main`. With every command in, the suite is about 2,700 tests and takes
13 minutes in one run on a laptop, mostly end-to-end tests that drive git in throwaway repos. So CI
splits it into 4 parts that run side by side, in jobs named like `test (3.11, 1 of 4)`. A part takes
3 to 4 minutes, and each job has 15. `tests/ci_parts.py` picks the files: it cuts the test files, in
path order, into 4 runs of about equal size, and counts an end-to-end file three times. A new test
file joins a part on its own. To run one part locally, run
`python -m pytest -q $(python tests/ci_parts.py 2 4)`. Plain `python -m pytest -q` still runs everything.

Reddy Review, the owner's QA bot, stays off in this repo: CMEM PUSH reviews and merges its own pull
requests. `EXCLUDE_REPOS` in the bot's service turns it off, and `.shawns-qa.toml` is the backstop.

The contract for contributors and agents is in [AGENTS.md](AGENTS.md).

## Evals and benchmarks

[`docs/process-review.md`](docs/process-review.md) is the end to end review of this pipeline: what
review caught on real merged changes, what can still slip through, what it does not look at, where
it repeats work, and the decisions left to the owner. The real-history cases and answers behind it
are in [`evals/real-history`](evals/real-history), and `tests/unit/test_real_history.py` recomputes
the numbers it quotes.

The first combined review of this repo (93 blocking findings, 12 confirmed by a failing test, all 12
real or partly real) is in [`evals/first-combined-review`](evals/first-combined-review), with
`tests/unit/test_first_combined_review.py` recomputing its numbers.

`evals/review/cases` holds small pull requests with known answers: some have a real defect, and the
rest are correct changes that only look risky. `eval` uses them to measure how often each
reviewer catches a defect, how often it raises a false alarm, and whether the merge score keeps safe and unsafe changes
apart. `tests/unit/test_eval_corpus.py` keeps every case valid, and `evals/review/README.md` explains
the format and how to add a case. The set has 24 cases: 16 defects, two in each of eight
categories, and 8 clean changes.
