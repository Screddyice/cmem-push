# CMEM PUSH

Take a change from a branch to production with commands that work in any repo: open the PR with
proof it was built test-first, review it adversarially, land it on staging, check staging against
production, and promote.

Every step is a `cmem-push` subcommand and a user-wide skill, so you can type `/cmem-pr` in Claude
Code or run `cmem-push pr` in a terminal.

Status: being built. Each section below is filled in by the PR that ships it.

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
they judge and report but change nothing.

The pipeline measures itself. `eval` runs the reviewers against 24 changes with known answers,
`bench` shows where each run spends its time and which steps never catch anything, and `policy`
turns both into a recommended reviewer order and pass mark. It recommends; it never changes the
settings itself.

Review runs without anyone watching it. A change that is too big is split into a stack of small
PRs. A blocking finding has to be proven with a failing test before it blocks, and a proven one is
fixed and reviewed again. When no reviewer answers, the next hourly run tries again. A PR that
runs out of tries is parked with a note on what is open, and the rest of the queue carries on.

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

_Not built yet._

## Development

_Not built yet._

The contract for contributors and agents is in [AGENTS.md](AGENTS.md).
