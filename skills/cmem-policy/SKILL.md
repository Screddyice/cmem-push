---
name: cmem-policy
description: Turn the eval and bench measurements into recommendations, by running `cmem-push policy`. Use to decide the reviewer order, the pass mark or the size limit, or whether extra review rounds pay for themselves.
---

# cmem-policy

```sh
cmem-push policy
```

It prints recommendations with the evidence behind each one:

- the reviewer order, from each reviewer's catch rate, false-alarm rate and speed;
- the pass mark: the lowest score that lets through few enough unsafe changes and blocks few
  enough clean ones, beside what the configured threshold does on the same data;
- a ready-to-paste `review.calibration`, from the newest review eval run;
- the size limit: the largest diff at which reviewers still answered nine times in ten;
- whether review rounds two and three pay for themselves, and which model's fixes verify most
  often.

It recommends and nothing more. It never edits the config, never merges and never closes
anything. To act on a recommendation, change `.cmem-push.json` and open that change with
`cmem-push pr`, so it is tested and reviewed like any other.

With too little data every answer is "not enough data", with the count it has and the count it
needs. `cmem-push eval review` adds reviewer data, and ordinary runs add the rest.

## Exit codes

- 0: the recommendations were printed. "Not enough data" is also exit 0.
- 1: not used by this command.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. It was run outside a git repo, or the ledger could not be opened. Run it again
  from the repo, or with `--repo PATH`.
