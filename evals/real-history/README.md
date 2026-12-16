# Real-history review benchmark

How well does one adversarial review do on changes that were really merged? This folder holds the
case list and every answer, so the numbers in [`docs/process-review.md`](../../docs/process-review.md)
can be recomputed. `tests/unit/test_real_history.py` recomputes them on every run.

## The cases (`cases.csv`)

42 pull requests merged into Claude Mem, read from its history and never changed.

| Label | Cases | How it was labelled |
|---|---|---|
| `defect`, severity `blocking` | 10 | A later commit fixes or reverts it and says what was wrong (`fix_sha`) |
| `defect`, severity `minor` | 10 | The same, for a problem that would not have justified blocking the merge |
| `clean` | 22 | Every line it added to `src/` is still there unchanged, and no later fix, hotfix or revert touches them |

Each row names the commit before the change (`base_sha`), the merged commit (`head_sha`) and the
pull request it came from. Three changes were committed without a pull request number and leave
`pr` empty; the two commits identify them. The reviewer was sent the pull request's title and description and the diff between
those two commits, with built bundles left out.

## The answers (`answers.csv`)

Each case was put once to Cursor and once to Devin: 84 asks. 80 were answered (Cursor 41, Devin
39); the other 4 got no answer and have `answered` set to `no`. Each call to a reviewer's CLI was
limited to 240 seconds. `seconds` is the whole ask from start to finish, which is why two of Devin's
answers show a little over 240.

| Column | Meaning |
|---|---|
| `blocking_findings`, `minor_findings` | How many findings of each kind the reviewer returned |
| `named` | On a defect case: JEV judged that a finding, of either kind, names the labelled defect |
| `caught` | On a blocking defect: a blocking finding names it. On a minor defect: any finding names it, so there `caught` equals `named` |
| `false_alarm` | On a clean case: the reviewer raised a blocking finding. On a blocking defect: it raised one and none names the defect. Empty on a minor defect |
| `score` | JEV's raw answer to "is this safe to merge?", from 0 to 1, given the reviewer's findings |

## What it shows

| Measure | Cursor | Devin |
|---|---|---|
| Blocking defects where a blocking finding names the defect | 5 of 10 | 4 of 10 |
| Blocking defects where any finding names the defect | 9 of 10 | 7 of 10 |
| Clean changes with a blocking finding | 15 of 21 | 8 of 19 |
| Answers that took more than 70 seconds | 11 of 41 | 10 of 39 |
| Answers that took more than 150 seconds | 1 of 41 | 4 of 39 |

Either reviewer caught 6 of the 10 blocking defects, and both caught 3. Of the 80 scored answers,
40 scored 0.05 or more, and 36 of those were safe to merge (clean, or a minor defect).

## What it does not show

- Ten blocking defects is a small sample. The 95% range for 5 of 10 is 24% to 76%.
- The proof step was not run here. It needs Claude Mem's own tests to run at each of the 42
  commits with its dependencies installed, and that has not been done.
- The findings themselves are not kept in this folder, only their counts and JEV's judgement of
  them.
