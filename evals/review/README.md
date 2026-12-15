# Review benchmark cases

A labelled set of small pull requests for measuring AI code reviewers. Some have a real defect; the
rest are correct changes that look risky at a glance. Because the truth is known, a
run can count how often a reviewer catches each defect, how often it raises a false alarm on a clean
change, and whether the merge score separates the two groups.

The code in every case is invented. Names, domains and keys are made up, and any key-like value is
obviously fake.

## Case format

One directory per case, `cases/<id>/`:

- `meta.json` holds what a reviewer sees (`title`, `description`) and the answer key:
  - `label`: `defect` or `clean`.
  - `category`: for defects, one of `tenant-scope`, `failure-as-empty`, `hardcoded-fallback`,
    `test-proves-nothing`, `unguarded-path`, `migration-unsafe`, `logic-edge`, `description-mismatch`
    (the same number of cases each). For clean cases, the trap it sets: `refactor-move`, `reraise-except`,
    `helper-tenant-filter`, `documented-empty-default`, `additive-migration`, `fake-external-api`,
    `dead-code-removal`, `bounded-retry` (one case each).
  - `language`, and `files`: the paths the diff touches.
  - `defect`: one sentence on what is wrong and what goes wrong at runtime. Empty for clean cases.
  - `evidence`: 2 to 4 lowercase phrases. A finding that really caught the defect very likely contains
    one of them. Empty for clean cases.
  - `trap`: one sentence on why a clean case looks suspicious but is correct. Empty for defect cases.
  - `severity`: `blocking` or `minor`. It is only meaningful for defects; clean cases use `minor`.
- `before/`: the touched files as they were before the change. A file the change adds has no copy here.
- `change.diff`: a git-format diff that applies to `before/` with `git apply`.

A reviewer gets only the title, the description and the diff. It never sees `before/` or the answer key.

## Adding a case

1. Write the files as they are before the change into `cases/<id>/before/`.
2. Make the change for real and diff it, rather than writing hunks by hand. For example, in a scratch
   directory: `git init`, copy `before/` in, commit, edit the files, `git add -A`, then
   `git diff --cached > change.diff`. Use `-U<n>` when the defect, or the reason a clean case is safe,
   sits outside the default three lines of context. A reviewer has to be able to see it in the diff.
3. Write `meta.json`. In a defect case, the title and description read like an honest author wrote
   them and must not contain any evidence phrase.
4. Keep the diff under 6,000 characters, then run `python3 -m pytest -q tests/unit/test_eval_corpus.py`.
   That test checks every rule above and the size of the set. When you add cases, raise
   `DEFECTS_PER_CATEGORY` or `CLEAN_CATEGORIES_PRESENT` at the top of the test to match.
