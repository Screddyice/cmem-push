---
name: cmem-pr
description: Open or update a pull request with proof that the change works, by running `cmem-push pr`. Use when a change on a branch is ready for a PR, when a PR is too big and has to be split, or to run the PR gates again.
---

# cmem-pr

Run it in the repo, on the branch that holds the change:

```sh
cmem-push pr
```

It runs the repo's lint, test and e2e commands in a clean worktree of the commit, so a file that
is not committed cannot make a test pass. It proves that a changed test fails on the base and
passes on the branch. It checks the diff for size, secrets, debug leftovers and a README change.
Then it pushes and opens the PR, or updates the one that is already open. A change over the size
limit becomes a stack of smaller PRs, each one tested on its own. When no smaller part passes on
its own, it opens one PR over the limit with a warning, and `cmem-push/size` fails on it. On a
branch whose first parts have landed, run it again: it goes on with the parts that are left.

- `--draft` opens the PR as a draft.
- `--no-tests-reason "<why>"` is for production code that changed with no test. The reason goes
  in the PR body.
- `--split` splits a PR that is already open and too big. `--no-split` fails instead of splitting.
- `--check` runs the gates and sets the `cmem-push/size` status without opening anything. CI
  runs this on every pull request, with `--base` and `--head` naming the commits.
- `--title`, `--what` and `--why` replace the text taken from the commits.

## Exit codes

- 0: the PR is open and every gate passed. Go on to `cmem-push review`.
- 1: a gate failed, and the output names it. Fix the change, commit, and run `cmem-push pr` again.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. A tool it needs is missing or signed out, a command timed out, or the branch does
  not hold the parts that already landed, so nothing was opened. Run `cmem-push doctor`, or merge
  the base into the branch, then run again. Blocked is never a pass.
