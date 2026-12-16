---
name: cmem-bench
description: Show where cmem-push runs spend their time and which steps never catch anything, by running `cmem-push bench`. Use when the path feels slow, before dropping or reordering a step, or to see how long PRs take from opened to production.
---

# cmem-bench

```sh
cmem-push bench
cmem-push bench --since 7d    # the default is 30d
```

It reads the ledger, and PR timestamps from GitHub when it can, and changes nothing. It prints:

- per command: runs, outcomes, median and 90th-percentile seconds;
- per step: how often it ran, how often it failed something, seconds per failure caught;
- review: rounds per PR, reviewer timeouts, JEV cost, findings fixed versus dismissed;
- flow: PR opened to staged, staged to promoted, and how many scheduled runs had nothing to do;
- escapes: merged PRs that were reverted or soon followed by a fix. This one is a heuristic.

It flags waste by rule, each flag with its numbers: a step that never fires, a schedule that
runs too often, a reviewer that times out too much, a review repeated on an unchanged commit.
Fewer than 20 runs of anything is reported as "not enough data", never as a clean result.

To act on a flag, change `.cmem-push.json` in a PR. `cmem-push policy` turns these numbers and
the eval results into recommendations.

## Exit codes

- 0: the report was printed.
- 1: not used by this command.
- 2: a wrong flag, for example a `--since` it cannot read. Correct it and run again.
- 3: blocked. It was run outside a git repo, or the ledger could not be opened. Run it again
  from the repo, or with `--repo PATH`.
