---
name: cmem-push
description: Take changes from a branch to production with CMEM PUSH, one gate after another. Use when asked to ship, land or release work in a repo that has a `.cmem-push.json`, or to run the whole path over the open pull requests.
---

# cmem-push

Run the path in this order. Stop at the first command that does not exit 0, do what its exit
code says, then carry on from that command.

```sh
cmem-push pr                      # your own new change: open the PR, then go straight to review
cmem-push triage                  # open PRs: take stock (only when the repo sets triage.verdicts)
cmem-push resolve --all --push    # only the PRs that cannot land as they are
cmem-push review --all
cmem-push stage
cmem-push preflight
cmem-push promote
```

`triage` and `resolve` are for PRs that are already open. In a repo with one long-lived branch,
`cmem-push preflight --pr N` runs before `stage` instead. Each command checks for itself what
it needs, so any of them can run alone: /cmem-pr, /cmem-triage, /cmem-resolve, /cmem-review,
/cmem-stage, /cmem-preflight, /cmem-promote. For setup and upkeep: /cmem-doctor, /cmem-init,
/cmem-install, /cmem-status. To measure the path itself: /cmem-eval, /cmem-bench, /cmem-policy.

The path runs without a person in the loop. No outcome is a question. A PR that cannot pass is
parked with a label and a comment, and the run goes on with the rest. Never merge by hand around
a failed gate, never use an admin bypass, and never report a blocked check as passed.

Every command takes `--repo PATH` and `--json`.

## Exit codes

- 0: done. Go on to the next command.
- 1: a gate failed, and the output names it. Fix it with a new commit or PR, then run the same
  command again. A failed review on your own branch is fixed by `cmem-push resolve --pr N --push`.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. A required tool or check could not run. That is never a pass. Run
  `cmem-push doctor` and fix what it names. When no reviewer answered, go on with the other PRs
  and run `cmem-push review --all` again later.
