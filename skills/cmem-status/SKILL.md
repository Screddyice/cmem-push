---
name: cmem-status
description: Show what cmem-push did lately in a repo by running `cmem-push status`. Use to see recent runs and their outcomes, how long pull requests took to open, and when staging and production last moved.
---

# cmem-status

```sh
cmem-push status
cmem-push status --json    # the same as one JSON object
```

It reads this channel's ledger and prints, for the repo: the last ten runs with command, outcome,
time taken, branch and commit; how many PRs were opened, with the last and the median time; the
last `stage` and `promote` runs; and the parked PRs with why each was parked. It asks GitHub which
PRs carry the label `parked`; when GitHub cannot be read it lists what the ledger remembers and
warns. It changes nothing.

A run that ended `failed` or `blocked` is where to look next: run that command again and read
what it names. A parked PR goes back in the queue when its label is taken off or a new commit
changes it. `cmem-push bench` goes deeper into where the time goes.

## Exit codes

- 0: the status was printed.
- 1: not used by this command.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. It was run outside a git repo, or the ledger could not be opened. Run it again
  from the repo, or with `--repo PATH`.
