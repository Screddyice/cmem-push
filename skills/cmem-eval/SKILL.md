---
name: cmem-eval
description: Measure how good the reviewers are on changes with known answers, by running `cmem-push eval review`. Use after a reviewer or its instructions changed, before changing the reviewer order or the pass mark, or when reviews look unreliable.
---

# cmem-eval

```sh
cmem-push eval review                               # every reviewer on every case
cmem-push eval review --reviewers a,b --limit 8     # a smaller run
cmem-push eval review --resume                      # go on with the newest run
```

The cases in `evals/review/cases/` are small labelled pull requests: seeded defects, and clean
changes that only look risky. Each reviewer gets what `review` would send for that PR. Every
answer is scored: did it catch the defect, did it raise a false alarm on a clean change, what
merge score follows, and how long it took. The run prints catch rate, false-alarm rate, noise,
median seconds and availability, per reviewer and per kind of defect.

Before it starts it prints how many reviewer and JEV calls it will make. It spends model calls,
so it never runs in CI. A reviewer that timed out is an error, never a pass, and the catch rate
over all cases counts it as a miss.

- `--cases GLOB` picks cases by id. `--jobs N` sets how many reviewers are asked at once
  (default 3).

## Exit codes

- 0: the results are recorded and printed. Go on to `cmem-push policy`.
- 1: not used by this command.
- 2: a wrong flag, or `--resume` with no run to go on with. Correct it and run again.
- 3: blocked. No reviewer or no JEV answered at all. `cmem-push doctor` shows which tool is
  down. Then run `cmem-push eval review --resume`, which asks only what has no result yet.
