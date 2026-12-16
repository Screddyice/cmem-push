---
name: cmem-promote
description: Move staging to production by running `cmem-push promote`. Use when staging is green and should be released, or to see what a promotion would do before it runs.
---

# cmem-promote

```sh
cmem-push promote --dry-run    # report only, change nothing
cmem-push promote
```

It needs a `cmem-push/staging` success on the staging head and a passing preflight. It pushes the
exact commit that preflight checked. If either branch moved in the meantime it stops. Then it
tags the release, runs the production deploy and smoke commands, backs up a configured sqlite
database before migrating it, and records the promotion. After that it lists the issues the
promoted PRs named and says which are still open.

CI runs this every 24 hours. `--manual` is for a run by hand and works only for an account with
admin permission on the repo.

## Exit codes

- 0: promoted, or there was nothing to promote.
- 1: a gate failed: preflight, the staging checks, an open incident, or the production smoke
  command. The output says whether production moved. Fix the cause through a PR, land it with
  `cmem-push stage`, and run promote again.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. A check could not run, or the account lacks the permission, so nothing was pushed.
  `cmem-push doctor` shows what is missing. Run promote again once it is back.
