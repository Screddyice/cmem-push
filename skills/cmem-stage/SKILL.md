---
name: cmem-stage
description: Land every ready pull request on the staging branch by running `cmem-push stage`. Use when reviewed PRs should be merged, or to find out why a PR is not landing.
---

# cmem-stage

```sh
cmem-push stage --dry-run    # what would land, and why each other PR is skipped
cmem-push stage
```

A PR is ready when it targets the base branch (a PR into production is moved there first), is not
a draft, has no `hold` label, merges cleanly, has green checks on its head, and has a
`cmem-push/review` success on that same commit from an account the repo trusts. A later part of
a stack `cmem-push pr` split is a draft only until it lands, and is marked ready then. When the
repo sets `triage.verdicts`, the last verdict must lead to `land`. Paths the repo forbids or
protects are checked too. `stage` merges the ready PRs one at a time, never with an admin
bypass. When the base has moved since a PR's checks ran, it tries the merge first and runs the
typecheck and the test command on what that merge would leave; with `stage.test_parts` above 1
the suite runs in that many parts at once. After each merge it checks that the contributor kept
the credit. Then it runs the staging deploy and smoke commands and sets `cmem-push/staging`.
Every skipped PR is listed with the reason.

A PR with a conflict is skipped and left for `cmem-push resolve`. A PR with no review status is
left for `cmem-push review`. Neither one stops the rest from landing.

An incident whose cause will not go away is closed by an admin with
`cmem-push stage --close-incident N --why "..."`, which does nothing else.

## Exit codes

- 0: every ready PR landed and staging passed its checks, or nothing was ready. Go on to
  `cmem-push preflight`.
- 1: a gate failed: the staging checks, the smoke command, or a merge that lost a contributor's
  credit. Nothing more lands while staging is red. The output names the merge that caused it. Fix
  it with a new PR, then run `cmem-push stage` again.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. The account cannot write to the repo, or a tool could not run, so nothing landed.
  `cmem-push doctor` shows what is missing. With read access only, use `--dry-run`.
