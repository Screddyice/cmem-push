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

CI (`.github/workflows/ci.yml`) runs the tests on Python 3.11 and 3.14, on every pull request and on
pushes to `staging` and `main`.

Reddy Review, the owner's QA bot, also reviews each pull request. `.shawns-qa.toml` tells it how to
run the tests and not to merge. It edits only pull requests that are ready for review, so ours stay
drafts until they are about to land.

The contract for contributors and agents is in [AGENTS.md](AGENTS.md).
