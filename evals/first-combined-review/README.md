# The first combined review of this repo

`blocking.csv` holds one row for each blocking finding the first combined review raised
(`cmem-push preflight --review`, 16 December 2026, staging `8b8d835` against production `22320ec`).
`run.json` holds the run's own figures: the two commits, the size of the diff as the tool cut it, the
time from the ledger, and the counts of findings. `tests/unit/test_first_combined_review.py` recomputes
every number quoted from the rows and checks the quoted figures against `run.json`.

The run: 2,444,095 bytes of diff across 381 files, cut into 102 pieces and read one after another by
one reviewer in
2 hours 47 minutes. It raised 93 blocking and 250 minor findings and failed.

| Column | Meaning |
|---|---|
| `finding` | Its place among the blocking findings, in the order the review listed them |
| `file` | The file the finding names first. Empty when it names none this could read |
| `proof` | `confirmed`: a second model wrote a test for it and the test failed. `disputed`: that model wrote no test, so the finding stopped blocking |
| `after_reading_the_code` | What a reading of the code found: `real`, `partly real` (real in a narrower case than described), `not real`, or `contract text` (the code was right and AGENTS.md disagreed with the README) |
| `fixed_in` | The pull request that fixed it |

The finding texts are not kept here: they are model output about code that has since changed.

## What to read into it

- All 12 findings confirmed by a failing test were real or partly real.
- Of the 81 disputed ones, a second reading found none real and one that was a contract line to
  correct.
- So 13 of the 93 blocking findings pointed at something to change.

One caution. The model that wrote the proofs and the readers that checked the disputed findings
belong to the model family that wrote the code. "None of 81 is real" is that family's reading of
its own work, not an independent one. The 250 minor findings were not read one by one.
