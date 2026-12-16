# Process review: what the pipeline catches, what it misses, what it costs

Written 2026-12-16, after every command was merged into `staging` and the tool was run on its own
repo. It covers the path a change takes: `pr`, `review`, `stage`, `preflight`, `promote`.

Where the numbers come from: the real-history cases and all 84 answers are in
[`evals/real-history`](../evals/real-history), and `tests/unit/test_real_history.py` recomputes
every real-history number quoted here. The known-answer cases are in `evals/review/cases`; their
results were taken on one machine and are not stored in the repo. Statements about what the code
does were checked by reading it. Where something was not measured, this says so.

## How review was measured

Three sets of cases, all scored the same way. On a case with a known defect: does a blocking
finding name that defect? On a clean case: does the reviewer raise a blocking finding at all? JEV
judges whether a finding names the defect.

| Set | Cases | What it showed |
|---|---|---|
| Known answers (written for the test) | 24: 16 defects, 14 of them blocking, and 8 clean | Cursor and Devin each named 14 of 14 blocking defects. A blocking finding on a clean change: Cursor 6 of 8, Devin 4 of 8. With every blocking finding checked by running code, 0 of 14 defects passed and 0 of 8 clean changes were blocked |
| The product's own `eval review` | The same 24 cases | Devin: caught 16 of 16, false alarms 2 of 7, median 11.7 s. Cursor: 16 of 16, 5 of 7, 30.3 s |
| Real history | 42 changes merged into Claude Mem: 10 with a blocking defect that a later commit fixed, 10 with a minor one, 22 clean | A blocking finding named the real defect: Cursor 5 of 10, Devin 4 of 10, either 6 of 10. Any finding named it, blocking or minor: Cursor 9 of 10, Devin 7 of 10. A blocking finding on a clean change: Cursor 15 of 21, Devin 8 of 19 |

In the real-history set each of the 42 cases was put to both reviewers, 84 asks. 80 were answered:
Cursor 41, Devin 39. That is why the clean counts are out of 21 and 19, not 22, and why times and
scores below are out of 41, 39 or 80.

The first two rows are two runs over the same 24 cases. The first counts the 14 blocking defects.
The product's `eval` counts all 16 defects, the two minor ones included.

The first two sets flatter the reviewers. Invented defects are easier to spot than real ones. The
real-history numbers are the ones to plan with, and ten defects is a small sample: the 95% range
for Cursor's 5 of 10 is 24% to 76%.

## What can slip through

1. **A real defect the reviewer does not call blocking.** On real history a single review named
   about half of the blocking defects in a blocking finding. More often it saw the defect and
   filed it as minor: some finding named it in 9 of 10 cases for Cursor and 7 of 10 for Devin, and
   a minor finding does not block. Devin raised no blocking finding at all on 3 of 10. Cursor
   raised one on all 10, but on 5 it was about something else. A finding about something else goes
   to the proof, and when it is disproven the change passes. A clean review is not evidence that a
   change is safe. The red-first test in `pr`, CI, the staging smoke and `preflight` are separate
   checks and stay necessary.
2. **The proof can be waved through by the author's model.** A blocking finding blocks only when a
   model writes a test that fails. If that model writes no test, the finding is marked disputed and
   stops blocking. By default the model is from the author's family (`resolve.host` is `claude`); it
   only steps aside for the reviewer's family. The proof rule has not been measured on real
   history. Doing so needs Claude Mem's dependencies installed at 42 commits.
3. **The merge score adds little.** Of 40 real-history answers that scored 0.05 or more, 36 were
   safe to merge. The 4 that were not were real blocking defects. The raw score is not a probability:
   a clean approval of this repo's own pull request scored 0.62 and failed the 0.80 mark. This repo
   now compares a measured probability (`review.calibration`); other repos need their own data.
4. **Run history in CI is best effort.** The ledger lives in the Actions cache. If the cache is
   evicted, an open incident, an unfinished deploy and the reasons pull requests were parked are
   gone. A production database backup made in CI lands in the same cache.
5. **Nothing stops a direct push.** On a free private repo there is no branch protection. The
   gates decide what the pipeline merges, not what a collaborator pushes.
6. **A failed production deploy is reported, not undone.** `promote` tags, deploys and runs the
   smoke command. If one fails it exits 1 and the next run tries again. There is no rollback.

## What review does not look at

- Only the diff, the pull request text, the repo's rule files, earlier findings and up to five
  past lessons. Not whole files, and not callers outside the diff.
- CI results go to the scorer, not to the reviewer. A red check is never put to a reviewer.
- Lockfiles and generated files are removed before review. There is no dependency, licence or
  supply-chain check, and no security pass beyond the secret patterns and the general review.
- When a diff is reviewed in pieces, a reviewer sees one piece and one summary line per other
  file. The only look across pieces is a re-check of a blocking finding that names another file.
- `preflight` rehearses migrations on empty tables unless a seed or a production copy is set. For
  Postgres it compares applied migrations and never runs them.
- A second round must use a different reviewer, not a different model family.

## Redundancies

- The suite runs on every pull request and again on the push to `staging` after the merge.
- Fixed: this repo's `e2e` command was a subset of its `test` command, so those tests ran twice.
  `e2e` is now `""` and `test` runs the whole suite once.
- Three separate "which tests already failed on the base" comparisons (`pr`, `stage`'s trial,
  `resolve`), each slightly different. The proof has a fourth.
- `review.hosted` posts a `/devin review` comment on every reviewed pull request. Nothing checks
  that Devin's GitHub app is installed. Here it does not appear to be, so the comment does nothing.
- The config block is kept in both `README.md` and `AGENTS.md`, and the README is over 150 KB.

## Inefficiencies

- A reviewer raises a blocking finding on half to two thirds of clean changes, and each one costs
  a proof. Before `commands.proof`, one proof here was a full run of the suite: the tool's review
  of its own pull request #76 took 28 minutes for one finding.
- The first promotion's combined review is cut into 102 pieces, reviewed one after another.
- Long steps print nothing until they end. A review can sit silent for half an hour.
- Reviewer cost is not measured anywhere. Only JEV spend and seconds are.

## The tool run on its own repo

- `review` of pull request #74: Devin approved with no findings and a raw score of 0.62, under the
  0.80 mark. Cursor timed out at 70 seconds twice and Grok once, so the review stopped with nobody
  left to ask. That led to #75 and #76.
- `review` of #76: Cursor raised one blocking finding and a test written for it failed, so it was
  confirmed. The README said one thing about a label and the code did another. The next commit fixed
  it. The review took 28 minutes.
- `eval review --resume` stored all 48 answers and then crashed (#75).
- `preflight`: passed, with two warnings. The rehearsal ran on empty tables, and production's
  `.env.example` declares none of the settings yet, which is expected before a first promotion.
- `promote --dry-run`: refused, for two stated reasons. There was no `cmem-push/staging` status,
  and many pull requests changed the same files, so it wants the combined review first.
- A trial of that combined review was stopped after 29 minutes. It had asked two reviewers; the
  rest of the time went to two full test runs for proofs (#80).

## The first combined review

Before the first promotion, `promote` asked for a combined review of everything `staging` held
(`preflight --review`). The data is in [`evals/first-combined-review`](../evals/first-combined-review).

- **The run.** 2,444,095 bytes of diff across 381 files, cut into 102 pieces and read one after
  another by one reviewer in
  2 hours 47 minutes. It raised 93 blocking and 250 minor findings and failed.
- **The proof.** A second model was asked for a failing test for each blocking finding. It wrote one
  for 12, and each failed, so those 12 were confirmed. For 81 it wrote none, so they were disputed
  and stopped blocking.
- **Reading the code.** All 12 findings confirmed by a failing test were real or partly real: 8 as
  described and 4 in a narrower case. They are fixed in #84, #85, #86 and #88. The 81 disputed ones
  were read again against the code: 80 not real, and one where the code was right and AGENTS.md
  disagreed with the README.
- **What that says.** 13 of the 93 blocking findings pointed at something to change. That matches
  the earlier measure on single pull requests (2 of 35): most blocking findings from one reviewer
  are not defects, and the test is what separates them.

What it showed about the pipeline itself:

- **The gate could not settle.** The combined review kept nothing about the pieces that passed
  (at least 90 of the 102, since 12 findings were confirmed). Each rerun would read all 102 again and, since a reviewer does not answer the same way twice,
  raise new findings in code that had passed. It now carries passed pieces, as a pull request
  review does (#87).
- **A proof could confirm without a test running.** A test file that could not be loaded, or a
  command that broke first, counted as a failing test (#85).
- **Nothing was printed for 2 hours 47 minutes** (#83).
- **The proof and the second reading are not independent.** Both were done by the model family that
  wrote the code. "None of 81 is real" is that family's reading of its own work. This is the second
  decision in the list below, and this run is the evidence for it.
- **The 250 minor findings were not read one by one.** Minor findings do not block.

## Fixed while doing this review

| PR | What was wrong |
|---|---|
| #74 | `policy` could never recommend a calibration that lets anything pass |
| #75 | `eval review --resume` crashed after storing every answer; this repo had no measured pass mark and did not trust its own CI account |
| #76 | The jury ended Cursor and Grok at 70 s and Devin at 150 s, not the 200 s `cmem-push` promised. On real changes 11 of 41 Cursor answers took longer than 70 s |
| #77 | `bench` showed JEV's bill a second time as "reviewers" |
| #78 | The hourly and daily workflows could overlap and lose each other's ledger rows |
| #79 | A stop-at-first-failure test command could hide failures in `stage` and `resolve` |
| #80 | Each proof ran the whole suite. `commands.proof` now also applies to `review` |
| #83 | Long commands printed nothing until they ended |
| #84 | `bench` counted a head as not passed when its only blocking finding had been disputed; `policy` ranked a reviewer on a rate with no cases behind it |
| #85 | A proof confirmed a finding when the test command failed without any test being seen to fail |
| #86 | `triage` could call a pull request landed from a commit subject alone, and told a contributor the wrong thing about credit |
| #87 | The combined review kept nothing between runs |
| #88 | Five edge cases from `pr` to `resolve`: a rule file dropped without a word, a split refused for a branch in use, a branch name read as a git option, a crash on a branch with no commit message, stray files committed by `resolve` |

## Decisions that are the owner's

1. **The 80% rule.** Keep the raw score as the bar (nothing passes without a person) or compare
   the calibrated probability as this repo now does. Recommended: calibrated, and treat "no
   confirmed blocking finding" as the real gate.
2. **Who writes the proof.** Recommended: never the author's model family, and a finding whose
   proof model writes no test stays blocking instead of disputed.
3. **One reviewer or two, and what to do with minor findings.** Two reviewers named 6 of 10 real
   defects in a blocking finding against 4 or 5 for one, at twice the reviews and twice the false
   alarms to disprove. Putting minor findings to the proof as well would reach the defects the
   reviewers saw and filed as minor, at the cost of many more proofs.
4. **Measure the proof rule on real history.** It needs approval to install Claude Mem's
   dependencies in a throwaway checkout.
5. **Reviewers.** Codex is signed out, and Devin's GitHub app does not appear to be connected.
   Either connect it or set `review.hosted` to false.
6. **Branch protection.** It needs a paid plan or a public repo.
