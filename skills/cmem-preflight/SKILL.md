---
name: cmem-preflight
description: Check that staging can go to production, by running `cmem-push preflight`. Use before a promotion, after a migration changed, or when a PR touches the database in a repo with one long-lived branch.
---

# cmem-preflight

```sh
cmem-push preflight
cmem-push preflight --pr N      # one-branch repos: check production against the PR head
cmem-push preflight --review    # one adversarial review of the whole staging diff
```

It answers three questions and writes a report: is the schema right, will the data migrate, and
what could fail.

- Every migration on production is still present and unchanged on staging, and new ones sort
  after the old ones.
- The pending migrations are rehearsed on a database built from production, then compared with a
  database built fresh from staging: row counts, integrity and foreign keys.
- When database URLs are set, the live schemas are compared with what the branches expect.
- Settings that staging declares and production does not are listed.

The result is the `cmem-push/preflight` status. `--review` sets `cmem-push/integration`, which
`promote` needs when two staged PRs touched the same file. It asks models, so CI never runs it.
A big diff is reviewed in pieces, and a rerun asks only about pieces that are new, changed or did
not pass before; the report says how many were asked and how many carried. `--review --force`
asks about every piece again.

- `--no-publish` sets no status. `--from REF --to REF` checks one ref against another and sets
  none. `--out FILE` also writes the report to a file.

## Exit codes

- 0: staging can go to production. Go on to `cmem-push promote`.
- 1: not safe. A migration was edited or is out of order, the rehearsal failed, or data would be
  lost. Fix it with a new migration in a new PR (never edit one that production already ran),
  land it with `cmem-push stage`, and run preflight again. With `--review`: a blocking finding,
  a low score, or a diff that matched a secret pattern; fix it through a PR the same way.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. A database, a tool, a reviewer or JEV could not be reached, so the check did not
  run. That is not a pass. `cmem-push doctor` shows what is missing. Run preflight again once it
  is back.
