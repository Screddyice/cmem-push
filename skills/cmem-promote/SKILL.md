---
name: cmem-promote
description: Move staging to production by running `cmem-push promote`. Use when staging is green and should be released, or to see what a promotion would do before it runs.
---

# cmem-promote

```sh
cmem-push promote --dry-run    # report only, change nothing
cmem-push promote
```

It needs a `cmem-push/staging` success and green checks on the staging head, no open incident,
and a passing preflight. When two of the PRs it promotes touched the same file, it also needs a
`cmem-push/integration` success: run `cmem-push preflight --review` to get one. If either branch
moved while it checked, it stops. It backs up a configured sqlite production database, pushes the
exact commit that preflight checked, tags it, runs the production deploy and smoke commands, and
records the promotion. After that it lists the issues the promoted PRs named and
says which are still open.

A deploy or smoke command that fails after production moved is not rolled back. The next run on
the same machine backs up and runs those commands again, even with nothing new to promote.

CI runs this every 24 hours. `--manual` is for a run by hand and works only for an account with
admin permission on the repo.

## Exit codes

- 0: promoted, or there was nothing to promote.
- 1: a gate failed: preflight, the staging checks, an open incident, a missing combined review,
  or the production deploy or smoke command. The output says whether production moved. Run
  `cmem-push preflight --review` for a missing combined review. Otherwise fix the cause through a
  PR, land it with `cmem-push stage`, and run promote again.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. A check could not run, or the account lacks the permission, so nothing was pushed.
  `cmem-push doctor` shows what is missing. Run promote again once it is back.
