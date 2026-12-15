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

_Not built yet._

## Development

_Not built yet._

The contract for contributors and agents is in [AGENTS.md](AGENTS.md).

## Evals and benchmarks

`evals/review/cases` holds small pull requests with known answers: some have a real defect, and the
rest are correct changes that only look risky. They will measure how often each reviewer catches a
defect, how often it raises a false alarm, and whether the merge score keeps safe and unsafe changes
apart. `tests/unit/test_eval_corpus.py` keeps every case valid, and `evals/review/README.md` explains
the format and how to add a case. The set has 24 cases: 16 defects, two in each of eight
categories, and 8 clean changes.
