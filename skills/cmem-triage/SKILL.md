---
name: cmem-triage
description: Take stock of the open pull requests and give each one a verdict, by running `cmem-push triage`. Use at the start of a pass over a repo's open PRs, to find PRs whose change already landed, or to decide what to land, finish, close or hold.
---

# cmem-triage

```sh
cmem-push triage             # open PRs into base and production; nothing on GitHub changes
cmem-push triage --pr N M    # only these PRs
cmem-push triage --apply     # also carry out the close and hold verdicts
```

For each open PR it reads what the ledger says happened before, gathers the facts without a
model (checks, conflicts, size, who may edit the branch, PRs that overlap), and tests whether the
change is already on the base branch. A reviewer then picks one verdict from the repo's
`triage.verdicts` and gives its evidence, and JEV checks that pick. A verdict JEV does not back
goes to a second reviewer on a different model. A PR that is still unsettled is recorded
`blocked` with both opinions, and nothing is closed on it.

Every verdict has a next step. `land` goes to `cmem-push stage` and `finish` to
`cmem-push resolve`. `close` and `hold` are carried out by `--apply`, which needs write access.
A close cites the commit or PR that made this one unnecessary, says how the author is credited,
and never deletes a branch.

- `--author LOGIN` and `--limit N` narrow the run.
- `--comment` posts each new verdict as one comment on its PR.

## Exit codes

- 0: every PR in the run has a verdict or a recorded reason. Go on to `cmem-push resolve --all`
  for the `finish` ones and `cmem-push stage` for the `land` ones.
- 1: not used by this command.
- 2: a wrong flag, a bad `.cmem-push.json`, or a PR number that is not open. Correct it and run
  again.
- 3: blocked. A reviewer, JEV, GitHub or Node did not answer for at least one PR, or `--apply` ran
  without write access. The verdicts that were reached are recorded. `cmem-push doctor` shows
  which tool is down. Go on with the PRs that have a verdict and run triage again later.
